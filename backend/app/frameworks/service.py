"""Deterministic investor-principle checklist evaluation service (T17)."""

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.frameworks.catalogue import (
    CATALOGUE_REVISION,
    CATALOGUE_VERSION,
    CRITERION_CATALOGUE,
    CRITERION_THRESHOLDS,
    DOMAIN_REQUIRED_RULES,
    FRAMEWORK_CATALOGUE,
    CriterionDefinition,
)
from app.frameworks.models import FrameworkAssessmentRun, FrameworkCriterionResult
from app.frameworks.schemas import (
    CriterionDefinitionRead,
    FrameworkAssessmentRequest,
    FrameworkDefinitionRead,
)
from app.growth.models import GrowthResult
from app.market_data.models import MarketObservation
from app.quality import rules as quality_rules
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.risks.models import RiskAssessmentRun, RiskRegisterEntry
from app.sector_templates import service as sector_template_service
from app.securities.models import Company, Security
from app.securities.service import NotFoundError, ValidationDomainError
from app.valuations.models import ValuationRun

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")


def list_frameworks() -> list[FrameworkDefinitionRead]:
    """Return all four principle-inspired frameworks and their criteria."""
    by_fw: dict[str, list[CriterionDefinitionRead]] = {
        fw.framework_id: [] for fw in FRAMEWORK_CATALOGUE
    }
    for c in CRITERION_CATALOGUE:
        by_fw[c.framework_id].append(
            CriterionDefinitionRead(
                criterion_id=c.criterion_id,
                framework_id=c.framework_id,  # type: ignore[arg-type]
                name=c.name,
                definition=c.definition,
                evaluation_logic=c.evaluation_logic,
                required_evidence=list(c.required_evidence),
                metric_ids=list(c.metric_ids),
                applicable_templates=list(c.applicable_templates),
                status_interpretation=c.status_interpretation,
                limitations=list(c.limitations),
            )
        )
    return [
        FrameworkDefinitionRead(
            framework_id=fw.framework_id,  # type: ignore[arg-type]
            name=fw.name,
            disclaimer=fw.disclaimer,
            description=fw.description,
            catalogue_version=fw.catalogue_version,
            revision=fw.revision,
            criteria=by_fw[fw.framework_id],
        )
        for fw in FRAMEWORK_CATALOGUE
    ]


def _select_eligible_periods(
    db: Session,
    company_id: UUID,
    payload: FrameworkAssessmentRequest,
) -> tuple[FinancialPeriod | None, list[FinancialPeriod]]:
    if payload.financial_period_id is not None:
        period = db.scalars(
            select(FinancialPeriod)
            .options(joinedload(FinancialPeriod.line_items))
            .where(
                FinancialPeriod.id == payload.financial_period_id,
                FinancialPeriod.company_id == company_id,
            )
        ).first()
        if period is None:
            raise NotFoundError(
                f"Financial period {payload.financial_period_id} not found for company."
            )
        if period.published_at is not None and period.published_at.date() > payload.assessment_date:
            raise ValidationDomainError("Selected period published_at is after assessment_date.")
        if period.published_at is None and period.period_end > payload.assessment_date:
            raise ValidationDomainError("Selected period period_end is after assessment_date.")
    else:
        period = None

    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.company_id == company_id)
    )
    if payload.reporting_basis is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == payload.reporting_basis)
    elif period is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == period.reporting_basis)

    candidates = list(
        db.scalars(
            stmt.order_by(
                FinancialPeriod.period_end.desc(),
                FinancialPeriod.reporting_basis.asc(),
            )
        )
        .unique()
        .all()
    )
    eligible = [
        p
        for p in candidates
        if (p.published_at is not None and p.published_at.date() <= payload.assessment_date)
        or (p.published_at is None and p.period_end <= payload.assessment_date)
    ]
    if period is None and eligible:
        if payload.reporting_basis is None:
            cons = [p for p in eligible if p.reporting_basis == "consolidated"]
            if cons:
                eligible = cons
        period = eligible[0]
    if period is not None:
        annuals = [
            p
            for p in eligible
            if p.reporting_frequency == "annual" and p.reporting_basis == period.reporting_basis
        ]
    else:
        annuals = [p for p in eligible if p.reporting_frequency == "annual"]
    return period, annuals


def _resolve_security(
    db: Session,
    company_id: UUID,
    security_id: UUID | None,
) -> Security | None:
    if security_id is not None:
        sec = db.get(Security, security_id)
        if sec is None or sec.company_id != company_id:
            raise ValidationDomainError(
                f"Security {security_id} does not belong to company {company_id}."
            )
        return sec
    equities = list(
        db.scalars(
            select(Security).where(
                Security.company_id == company_id,
                Security.security_type == "EQUITY",
                Security.listing_status == "ACTIVE",
            )
        ).all()
    )
    return equities[0] if len(equities) == 1 else None


def _get_t10_scope(
    db: Session,
    period: FinancialPeriod,
) -> tuple[set[str], set[str], dict[str, Any]]:
    validations = list(
        db.scalars(
            select(ValidationResult).where(
                ValidationResult.rule_set_id == quality_rules.RULE_SET_ID,
                ValidationResult.entity_type == "financial_period",
                ValidationResult.entity_id == period.id,
                ValidationResult.financial_period_id == period.id,
                ValidationResult.company_id == period.company_id,
            )
        ).all()
    )
    evaluated = {v.rule_id for v in validations}
    failed_errors = {
        v.rule_id for v in validations if v.status == "failed" and v.severity == "error"
    }
    refs = {
        "period_id": str(period.id),
        "rules": [
            {"rule_id": v.rule_id, "status": v.status, "severity": v.severity} for v in validations
        ],
    }
    return evaluated, failed_errors, refs


def _ratio_val(ratios: dict[str, RatioResult], rid: str) -> RatioResult | None:
    r = ratios.get(rid)
    if r is None or r.status != "calculated" or r.ratio_value is None:
        return None
    return r


def _growth_val(growths: dict[str, GrowthResult], mid: str) -> GrowthResult | None:
    g = growths.get(mid)
    if g is None or g.status != "calculated" or g.growth_pct is None:
        return None
    return g


def _risk_status_to_level(entry: RiskRegisterEntry | None) -> str | None:
    if entry is None or entry.assessment_status != "assessed":
        return None
    rank = {"low": 1, "medium": 2, "high": 3}
    inv = {1: "low", 2: "medium", 3: "high"}
    return inv[max(rank.get(entry.likelihood, 3), rank.get(entry.impact, 3))]


def _evaluate_criterion(
    c: CriterionDefinition,
    *,
    db: Session,
    template_id: str,
    security: Security | None,
    period: FinancialPeriod | None,
    annuals: list[FinancialPeriod],
    annual_t10_by_id: dict[UUID, tuple[set[str], set[str], dict[str, Any]]],
    items: dict[tuple[str, str], FinancialLineItem],
    ratios: dict[str, RatioResult],
    growths: dict[str, GrowthResult],
    all_annual_growths: list[GrowthResult],
    valuations: dict[str, ValuationRun],
    risk_run: RiskAssessmentRun | None,
    risk_entries: dict[str, RiskRegisterEntry],
    evaluated_t10: set[str],
    failed_t10: set[str],
    t10_refs: dict[str, Any],
    prov_period: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]], dict[str, Any], str | None, dict[str, Any], list[str]]:
    """Evaluate a single applicable criterion deterministically."""
    cid = c.criterion_id
    req_rules = DOMAIN_REQUIRED_RULES[c.quality_domain]

    if req_rules:
        if period is None:
            return (
                "insufficient",
                "No eligible financial period <= assessment_date.",
                [],
                {},
                None,
                {},
                ["financial_period"],
            )
        missing_t10 = [r for r in req_rules if r not in evaluated_t10]
        failed_domain = [r for r in req_rules if r in failed_t10]
        if failed_domain or missing_t10:
            msg = (
                f"Blocked by failed T10 rules: {', '.join(failed_domain)}."
                if failed_domain
                else f"Incomplete T10 validation coverage: {', '.join(missing_t10)}."
            )
            return (
                "insufficient",
                msg,
                [],
                {},
                None,
                prov_period,
                [f"quality.{r}" for r in (failed_domain or missing_t10)],
            )

    if cid == "BUF_PROFITABILITY_CONSISTENCY":
        key = (
            "operating_profit_margin"
            if template_id == "non_financial_operating_company"
            else "net_profit_margin"
        )
        r = _ratio_val(ratios, key)
        if r is None or r.ratio_value is None:
            return (
                "insufficient",
                f"Missing canonical T11 ratio '{key}'.",
                [],
                {},
                None,
                prov_period,
                [f"ratio.{key}"],
            )
        val = r.ratio_value
        if val >= Decimal("0.15"):
            st = "pass"
        elif val >= Decimal("0.08"):
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"Canonical T11 {key} is {val} ({st}).",
            [{"source": "t11", "ratio_id": key, "value": str(val), "unit": r.unit}],
            {key: str(val)},
            r.unit,
            prov_period,
            [],
        )

    if cid == "BUF_ROE_AND_CAPITAL_EFFICIENCY":
        roe = _ratio_val(ratios, "roe")
        if roe is None or roe.ratio_value is None:
            return (
                "insufficient",
                "Missing canonical T11 ratio 'roe'.",
                [],
                {},
                None,
                prov_period,
                ["ratio.roe"],
            )
        ev = [{"source": "t11", "ratio_id": "roe", "value": str(roe.ratio_value)}]
        mv = {"roe": str(roe.ratio_value)}
        if template_id == "non_financial_operating_company":
            roce = _ratio_val(ratios, "roce")
            if roce is None or roce.ratio_value is None:
                return (
                    "insufficient",
                    "Missing canonical T11 ratio 'roce'.",
                    ev,
                    mv,
                    roe.unit,
                    prov_period,
                    ["ratio.roce"],
                )
            ev.append({"source": "t11", "ratio_id": "roce", "value": str(roce.ratio_value)})
            mv["roce"] = str(roce.ratio_value)
            if roe.ratio_value >= Decimal("0.15") and roce.ratio_value >= Decimal("0.15"):
                st = "pass"
            elif roe.ratio_value >= Decimal("0.10") and roce.ratio_value >= Decimal("0.10"):
                st = "concern"
            else:
                st = "fail"
            return (
                st,
                f"ROE={roe.ratio_value}, ROCE={roce.ratio_value}.",
                ev,
                mv,
                "ratio",
                prov_period,
                [],
            )
        if roe.ratio_value >= Decimal("0.15"):
            st = "pass"
        elif roe.ratio_value >= Decimal("0.10"):
            st = "concern"
        else:
            st = "fail"
        return st, f"ROE={roe.ratio_value}.", ev, mv, "ratio", prov_period, []

    if cid == "BUF_DEBT_AND_INTEREST_COVERAGE":
        dte = _ratio_val(ratios, "debt_to_equity")
        ic = _ratio_val(ratios, "interest_coverage")
        miss = [
            k
            for k, v in (("ratio.debt_to_equity", dte), ("ratio.interest_coverage", ic))
            if v is None
        ]
        if miss or dte is None or ic is None or dte.ratio_value is None or ic.ratio_value is None:
            return (
                "insufficient",
                "Missing debt_to_equity or interest_coverage.",
                [],
                {},
                None,
                prov_period,
                miss,
            )
        ev = [
            {"source": "t11", "ratio_id": "debt_to_equity", "value": str(dte.ratio_value)},
            {"source": "t11", "ratio_id": "interest_coverage", "value": str(ic.ratio_value)},
        ]
        mv = {"debt_to_equity": str(dte.ratio_value), "interest_coverage": str(ic.ratio_value)}
        if _ZERO <= dte.ratio_value <= Decimal("0.5") and ic.ratio_value >= Decimal("5.0"):
            st = "pass"
        elif _ZERO <= dte.ratio_value <= Decimal("1.0") and ic.ratio_value >= Decimal("2.5"):
            st = "concern"
        else:
            st = "fail"
        return st, f"D/E={dte.ratio_value}, IC={ic.ratio_value}.", ev, mv, "ratio", prov_period, []

    if cid == "BUF_OCF_AND_EARNINGS_QUALITY":
        ocf = items.get(("cash_flow", "operating_cash_flow"))
        pat = items.get(("income_statement", "profit_after_tax"))
        if ocf is None or ocf.reported_value is None or pat is None or pat.reported_value is None:
            miss = [
                k
                for k, v in (
                    ("cash_flow.operating_cash_flow", ocf),
                    ("income_statement.profit_after_tax", pat),
                )
                if v is None or v.reported_value is None
            ]
            return "insufficient", "Missing OCF or PAT.", [], {}, None, prov_period, miss
        if ocf.unit != pat.unit:
            return (
                "insufficient",
                "Incompatible units between OCF and PAT.",
                [],
                {},
                None,
                prov_period,
                ["unit_mismatch"],
            )
        ev = [
            {
                "source": "t09",
                "metric": "operating_cash_flow",
                "value": str(ocf.reported_value),
                "unit": ocf.unit,
            },
            {
                "source": "t09",
                "metric": "profit_after_tax",
                "value": str(pat.reported_value),
                "unit": pat.unit,
            },
        ]
        mv = {
            "operating_cash_flow": str(ocf.reported_value),
            "profit_after_tax": str(pat.reported_value),
        }
        if ocf.reported_value <= _ZERO:
            st = "fail"
        elif ocf.reported_value >= pat.reported_value:
            st = "pass"
        else:
            st = "concern"
        return (
            st,
            f"OCF={ocf.reported_value}, PAT={pat.reported_value}.",
            ev,
            mv,
            ocf.unit,
            prov_period,
            [],
        )

    if cid == "BUF_RESILIENCE_AND_GROWTH":
        rg = _growth_val(growths, "revenue_growth")
        pg = _growth_val(growths, "net_profit_growth")
        miss = [
            k
            for k, v in (("growth.revenue_growth", rg), ("growth.net_profit_growth", pg))
            if v is None
        ]
        if miss or rg is None or pg is None or rg.growth_pct is None or pg.growth_pct is None:
            return (
                "insufficient",
                "Missing T12 revenue_growth or net_profit_growth.",
                [],
                {},
                None,
                prov_period,
                miss,
            )
        ev = [
            {"source": "t12", "metric": "revenue_growth", "value": str(rg.growth_pct)},
            {"source": "t12", "metric": "net_profit_growth", "value": str(pg.growth_pct)},
        ]
        mv = {"revenue_growth": str(rg.growth_pct), "net_profit_growth": str(pg.growth_pct)}
        if rg.growth_pct >= Decimal("5") and pg.growth_pct >= Decimal("5"):
            st = "pass"
        elif rg.growth_pct >= _ZERO and pg.growth_pct >= _ZERO:
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"Rev growth={rg.growth_pct}%, PAT growth={pg.growth_pct}%.",
            ev,
            mv,
            "percentage",
            prov_period,
            [],
        )

    if cid == "GRH_FINANCIAL_STRENGTH_LIQUIDITY":
        cr = _ratio_val(ratios, "current_ratio")
        dte = _ratio_val(ratios, "debt_to_equity")
        miss = [
            k for k, v in (("ratio.current_ratio", cr), ("ratio.debt_to_equity", dte)) if v is None
        ]
        if miss or cr is None or dte is None or cr.ratio_value is None or dte.ratio_value is None:
            return (
                "insufficient",
                "Missing current_ratio or debt_to_equity.",
                [],
                {},
                None,
                prov_period,
                miss,
            )
        ev = [
            {"source": "t11", "ratio_id": "current_ratio", "value": str(cr.ratio_value)},
            {"source": "t11", "ratio_id": "debt_to_equity", "value": str(dte.ratio_value)},
        ]
        mv = {"current_ratio": str(cr.ratio_value), "debt_to_equity": str(dte.ratio_value)}
        if cr.ratio_value >= Decimal("2.0") and _ZERO <= dte.ratio_value <= Decimal("1.0"):
            st = "pass"
        elif cr.ratio_value >= Decimal("1.25") and _ZERO <= dte.ratio_value <= Decimal("1.5"):
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"Current ratio={cr.ratio_value}, D/E={dte.ratio_value}.",
            ev,
            mv,
            "ratio",
            prov_period,
            [],
        )

    if cid == "GRH_EARNINGS_CONSISTENCY":
        req_is = DOMAIN_REQUIRED_RULES["income_statement"]
        pats: list[Decimal] = []
        ev = []
        checked_periods: list[dict[str, Any]] = []
        for p in annuals[:3]:
            p_eval, p_fail, p_refs = annual_t10_by_id.get(p.id, (set(), set(), {}))
            missing_is = [r for r in req_is if r not in p_eval]
            failed_is = [r for r in req_is if r in p_fail]
            t10_valid = not missing_is and not failed_is
            p_item = next(
                (
                    i
                    for i in p.line_items
                    if i.statement_type == "income_statement"
                    and i.metric_key == "profit_after_tax"
                    and i.reported_value is not None
                ),
                None,
            )
            checked_periods.append(
                {
                    "financial_period_id": str(p.id),
                    "period_end": p.period_end.isoformat(),
                    "published_at": p.published_at.isoformat() if p.published_at else None,
                    "data_source_id": str(p.data_source_id),
                    "retrieval_id": str(p.retrieval_id),
                    "normalized_record_id": str(p.normalized_record_id),
                    "t10_valid": t10_valid,
                    "missing_t10_rules": missing_is,
                    "failed_t10_rules": failed_is,
                    "validation_refs": p_refs,
                }
            )
            if not t10_valid:
                continue
            if p_item is not None and p_item.reported_value is not None:
                pats.append(p_item.reported_value)
                ev.append(
                    {
                        "financial_period_id": str(p.id),
                        "period_end": p.period_end.isoformat(),
                        "profit_after_tax": str(p_item.reported_value),
                        "t10_valid": True,
                    }
                )
        hist_prov = {"selected_period": prov_period, "periods_checked": checked_periods}
        if len(pats) < 2:
            return (
                "insufficient",
                "Need >= 2 T10-validated annual periods with profit_after_tax.",
                ev,
                {"validated_annual_periods": len(pats)},
                None,
                hist_prov,
                ["annual_periods_t10_validated(>=2)"],
            )
        losses = sum(1 for x in pats if x <= _ZERO)
        st = "pass" if losses == 0 else ("concern" if losses == 1 else "fail")
        return (
            st,
            f"Checked {len(pats)} T10-validated annual periods; {losses} non-positive.",
            ev,
            {"annual_periods_checked": len(pats), "losses": losses},
            None,
            hist_prov,
            [],
        )

    if cid == "GRH_VALUATION_MULTIPLES":
        pb_run = valuations.get("pb")
        pe_run = valuations.get("pe")
        if template_id == "lender_nbfc":
            if pb_run is None or pb_run.multiple_value is None:
                return (
                    "insufficient",
                    "Missing calculated T15 P/B valuation.",
                    [],
                    {},
                    None,
                    {},
                    ["valuation.pb"],
                )
            pb_v = pb_run.multiple_value
            if pb_v <= _ZERO:
                return (
                    "fail",
                    f"Non-positive lender P/B ({pb_v}) is not meaningful.",
                    [{"source": "t15", "method": "pb", "value": str(pb_v)}],
                    {"pb": str(pb_v)},
                    "multiple",
                    {"valuation_run_id": str(pb_run.id)},
                    [],
                )
            st = (
                "pass"
                if pb_v <= Decimal("1.5")
                else ("concern" if pb_v <= Decimal("3.0") else "fail")
            )
            return (
                st,
                f"Lender P/B={pb_v}.",
                [{"source": "t15", "method": "pb", "value": str(pb_v)}],
                {"pb": str(pb_v)},
                "multiple",
                {"valuation_run_id": str(pb_run.id)},
                [],
            )
        if (
            pe_run is None
            or pe_run.multiple_value is None
            or pb_run is None
            or pb_run.multiple_value is None
        ):
            miss = [
                k
                for k, v in (("valuation.pe", pe_run), ("valuation.pb", pb_run))
                if v is None or v.multiple_value is None
            ]
            return "insufficient", "Missing calculated T15 P/E or P/B.", [], {}, None, {}, miss
        pe_v, pb_v = pe_run.multiple_value, pb_run.multiple_value
        if pe_v <= _ZERO or pb_v <= _ZERO:
            return (
                "fail",
                f"Non-positive multiple (P/E={pe_v}, P/B={pb_v}) is not meaningful.",
                [{"source": "t15", "pe": str(pe_v), "pb": str(pb_v)}],
                {"pe": str(pe_v), "pb": str(pb_v)},
                "multiple",
                {"pe_run_id": str(pe_run.id), "pb_run_id": str(pb_run.id)},
                [],
            )
        if pe_v <= Decimal("15") and pb_v <= Decimal("1.5"):
            st = "pass"
        elif pe_v <= Decimal("25") and pb_v <= Decimal("3.0"):
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"P/E={pe_v}, P/B={pb_v}.",
            [{"source": "t15", "pe": str(pe_v), "pb": str(pb_v)}],
            {"pe": str(pe_v), "pb": str(pb_v)},
            "multiple",
            {"pe_run_id": str(pe_run.id), "pb_run_id": str(pb_run.id)},
            [],
        )

    if cid == "GRH_MARGIN_OF_SAFETY":
        if security is None:
            return (
                "insufficient",
                "Ambiguous or missing security selection; specify security_id for "
                "margin-of-safety comparison.",
                [],
                {},
                None,
                {},
                ["security_id"],
            )
        m_id = "fcff_dcf" if template_id == "non_financial_operating_company" else "residual_income"
        v_run = valuations.get(m_id)
        if v_run is None or v_run.intrinsic_value_per_share is None:
            return (
                "insufficient",
                "Missing T15 intrinsic value per share.",
                [],
                {},
                None,
                {},
                [f"valuation.{m_id}.intrinsic_value_per_share"],
            )
        target_sec_id = v_run.security_id
        if target_sec_id is None or (security is not None and target_sec_id != security.id):
            return (
                "insufficient",
                "Valuation run lacks matching security_id for margin-of-safety comparison.",
                [],
                {},
                None,
                {"valuation_run_id": str(v_run.id)},
                ["valuation.security_id"],
            )
        if v_run.price_date is not None:
            aligned_obs = db.scalars(
                select(MarketObservation).where(
                    MarketObservation.security_id == target_sec_id,
                    MarketObservation.adjustment_policy == "unadjusted",
                    MarketObservation.trading_date == v_run.price_date,
                )
            ).first()
        else:
            aligned_obs = db.scalars(
                select(MarketObservation)
                .where(
                    MarketObservation.security_id == target_sec_id,
                    MarketObservation.adjustment_policy == "unadjusted",
                    MarketObservation.trading_date <= v_run.valuation_date,
                )
                .order_by(MarketObservation.trading_date.desc())
            ).first()
        if aligned_obs is None:
            return (
                "insufficient",
                "No temporally aligned unadjusted market observation found for valuation.",
                [],
                {},
                None,
                {
                    "valuation_run_id": str(v_run.id),
                    "security_id": str(target_sec_id),
                    "valuation_date": v_run.valuation_date.isoformat(),
                    "valuation_price_date": (
                        v_run.price_date.isoformat() if v_run.price_date else None
                    ),
                },
                ["market.close_aligned"],
            )
        intr = v_run.intrinsic_value_per_share
        aligned_prov = {
            "valuation_run_id": str(v_run.id),
            "valuation_date": v_run.valuation_date.isoformat(),
            "valuation_price_date": (v_run.price_date.isoformat() if v_run.price_date else None),
            "security_id": str(target_sec_id),
            "market_observation_id": str(aligned_obs.id),
            "trading_date": aligned_obs.trading_date.isoformat(),
        }
        if intr <= _ZERO:
            return (
                "fail",
                "Non-positive intrinsic value per share.",
                [
                    {
                        "intrinsic": str(intr),
                        "close": str(aligned_obs.close),
                        "trading_date": aligned_obs.trading_date.isoformat(),
                    }
                ],
                {"intrinsic": str(intr), "close": str(aligned_obs.close)},
                v_run.currency,
                aligned_prov,
                [],
            )
        mos = (intr - aligned_obs.close) / intr
        st = "pass" if mos >= Decimal("0.30") else ("concern" if mos > _ZERO else "fail")
        return (
            st,
            f"Margin of safety={(mos * _HUNDRED):.2f}%.",
            [
                {
                    "intrinsic": str(intr),
                    "close": str(aligned_obs.close),
                    "mos": str(mos),
                    "trading_date": aligned_obs.trading_date.isoformat(),
                    "valuation_run_id": str(v_run.id),
                    "market_observation_id": str(aligned_obs.id),
                }
            ],
            {"margin_of_safety": str(mos)},
            "ratio",
            aligned_prov,
            [],
        )

    if cid == "LYN_REVENUE_AND_EARNINGS_GROWTH":
        rg = _growth_val(growths, "revenue_growth")
        eg = _growth_val(growths, "eps_growth") or _growth_val(growths, "net_profit_growth")
        if rg is None or eg is None or rg.growth_pct is None or eg.growth_pct is None:
            miss = [
                k
                for k, v in (("growth.revenue_growth", rg), ("growth.eps_or_pat_growth", eg))
                if v is None
            ]
            return (
                "insufficient",
                "Missing T12 revenue or earnings growth.",
                [],
                {},
                None,
                prov_period,
                miss,
            )
        if rg.growth_pct >= Decimal("15") and eg.growth_pct >= Decimal("15"):
            st = "pass"
        elif rg.growth_pct >= Decimal("5") and eg.growth_pct >= Decimal("5"):
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"Revenue growth={rg.growth_pct}%, earnings growth={eg.growth_pct}%.",
            [{"revenue_growth": str(rg.growth_pct), "earnings_growth": str(eg.growth_pct)}],
            {"revenue_growth": str(rg.growth_pct), "earnings_growth": str(eg.growth_pct)},
            "percentage",
            prov_period,
            [],
        )

    if cid == "LYN_GROWTH_CONSISTENCY":
        vals = [
            g.growth_pct
            for g in all_annual_growths
            if g.metric_id == "net_profit_growth"
            and g.status == "calculated"
            and g.growth_pct is not None
        ]
        if len(vals) < 2:
            return (
                "insufficient",
                "Need >= 2 T12 net_profit_growth observations.",
                [],
                {},
                None,
                prov_period,
                ["growth.net_profit_growth(>=2)"],
            )
        if all(v > _ZERO for v in vals[:3]):
            st = "pass"
        elif any(v > _ZERO for v in vals[:3]) and vals[0] >= _ZERO:
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"Recent annual net_profit_growth values: {[str(v) for v in vals[:3]]}.",
            [{"net_profit_growth_history": [str(v) for v in vals[:3]]}],
            {"observations": len(vals[:3])},
            "percentage",
            prov_period,
            [],
        )

    if cid == "LYN_DEBT_VS_PERFORMANCE":
        dte = _ratio_val(ratios, "debt_to_equity")
        if dte is None or dte.ratio_value is None:
            return (
                "insufficient",
                "Missing canonical T11 debt_to_equity.",
                [],
                {},
                None,
                prov_period,
                ["ratio.debt_to_equity"],
            )
        if _ZERO <= dte.ratio_value <= Decimal("0.8"):
            st = "pass"
        elif _ZERO <= dte.ratio_value <= Decimal("1.5"):
            st = "concern"
        else:
            st = "fail"
        return (
            st,
            f"debt_to_equity={dte.ratio_value}.",
            [{"source": "t11", "ratio_id": "debt_to_equity", "value": str(dte.ratio_value)}],
            {"debt_to_equity": str(dte.ratio_value)},
            "ratio",
            prov_period,
            [],
        )

    if cid == "LYN_PEG_DISCIPLINE":
        pe_run = valuations.get("pe")
        eg = _growth_val(growths, "eps_growth")
        if pe_run is None or pe_run.multiple_value is None or eg is None or eg.growth_pct is None:
            miss = []
            if pe_run is None or pe_run.multiple_value is None:
                miss.append("valuation.pe")
            if eg is None or eg.growth_pct is None:
                miss.append("growth.eps_growth")
            return "insufficient", "Missing T15 P/E or T12 eps_growth.", [], {}, None, {}, miss
        if pe_run.multiple_value <= _ZERO:
            return (
                "fail",
                f"Non-positive P/E ({pe_run.multiple_value}) is not meaningful for PEG.",
                [{"pe": str(pe_run.multiple_value), "eps_growth": str(eg.growth_pct)}],
                {"pe": str(pe_run.multiple_value), "eps_growth": str(eg.growth_pct)},
                "ratio",
                {"valuation_run_id": str(pe_run.id)},
                [],
            )
        if eg.growth_pct <= _ZERO:
            return (
                "fail",
                f"Non-positive EPS growth ({eg.growth_pct}%) makes PEG unfavorable.",
                [{"pe": str(pe_run.multiple_value), "eps_growth": str(eg.growth_pct)}],
                {"pe": str(pe_run.multiple_value), "eps_growth": str(eg.growth_pct)},
                "ratio",
                {"valuation_run_id": str(pe_run.id)},
                [],
            )
        peg = pe_run.multiple_value / eg.growth_pct
        st = "pass" if peg <= Decimal("1.0") else ("concern" if peg <= Decimal("1.5") else "fail")
        return (
            st,
            f"PEG={peg:.4f} (P/E={pe_run.multiple_value}, EPS growth={eg.growth_pct}%).",
            [{"peg": str(peg)}],
            {"peg": str(peg)},
            "ratio",
            {"valuation_run_id": str(pe_run.id)},
            [],
        )

    # Dimon-inspired risk lens (T16 reuse)
    if risk_run is None:
        return (
            "insufficient",
            "No eligible T16 RiskAssessmentRun <= assessment_date.",
            [],
            {},
            None,
            {},
            ["risk_assessment_run"],
        )

    r_prov = {"risk_assessment_run_id": str(risk_run.id)}
    rank = {"low": 1, "medium": 2, "high": 3}

    def _combine_risk_entries(
        rule_ids: tuple[str, ...],
    ) -> tuple[str, str, list[dict[str, Any]], dict[str, Any], list[str]]:
        levels: list[int] = []
        ev_list: list[dict[str, Any]] = []
        mv_map: dict[str, Any] = {}
        miss_list: list[str] = []
        for rk in rule_ids:
            ent = risk_entries.get(rk)
            lvl = _risk_status_to_level(ent)
            if lvl is None or ent is None:
                miss_list.append(f"risk.{rk}")
            else:
                levels.append(rank[lvl])
                ev_list.append({"rule_id": rk, "likelihood": ent.likelihood, "impact": ent.impact})
                mv_map[rk] = f"{ent.likelihood}/{ent.impact}"
        if miss_list:
            return (
                "insufficient",
                f"Incomplete T16 risk evidence: {', '.join(miss_list)}.",
                ev_list,
                mv_map,
                miss_list,
            )
        worst = max(levels)
        st_out = "pass" if worst == 1 else ("concern" if worst == 2 else "fail")
        return st_out, f"Evaluated T16 rules {list(rule_ids)}.", ev_list, mv_map, []

    if cid == "DIM_LIQUIDITY_AND_FUNDING":
        target = (
            ("RISK_LIQ_WORKING_CAPITAL_PRESSURE",)
            if template_id == "non_financial_operating_company"
            else ("RISK_LIQ_LENDER_FUNDING_AND_ROA",)
        )
        st, msg, ev, mv, miss = _combine_risk_entries(target)
        return st, msg, ev, mv, None, r_prov, miss

    if cid == "DIM_CREDIT_AND_CAPITAL_FORTRESS":
        st, msg, ev, mv, miss = _combine_risk_entries(
            ("RISK_CRD_ASSET_QUALITY_NPA", "RISK_CRD_CAPITAL_ADEQUACY")
        )
        return st, msg, ev, mv, None, r_prov, miss

    if cid == "DIM_LEVERAGE_AND_COVERAGE":
        st, msg, ev, mv, miss = _combine_risk_entries(
            ("RISK_FIN_HIGH_LEVERAGE", "RISK_FIN_LOW_INTEREST_COVERAGE")
        )
        return st, msg, ev, mv, None, r_prov, miss

    if cid == "DIM_GOVERNANCE_AND_DISCLOSURE":
        st, msg, ev, mv, miss = _combine_risk_entries(
            ("RISK_GOV_DISCLOSURE_AND_QUALITY", "RISK_GOV_CONCENTRATION_AND_RELATED_PARTY")
        )
        return st, msg, ev, mv, None, r_prov, miss

    # DIM_MACRO_AND_STRESS_RESILIENCE
    macro_ent = risk_entries.get("RISK_MAC_RATE_FX_COMMODITY")
    macro_lvl = _risk_status_to_level(macro_ent)
    calc_stresses = [
        s for s in (risk_run.stress_results_json or []) if s.get("status") == "calculated"
    ]
    if macro_lvl is None or not calc_stresses:
        miss_m = []
        if macro_lvl is None:
            miss_m.append("risk.RISK_MAC_RATE_FX_COMMODITY")
        if not calc_stresses:
            miss_m.append("risk.stress_results")
        return (
            "insufficient",
            "Missing assessed macro exposure or calculated stress tests.",
            [],
            {},
            None,
            r_prov,
            miss_m,
        )
    st = "pass" if macro_lvl == "low" else ("concern" if macro_lvl == "medium" else "fail")
    return (
        st,
        f"Macro risk={macro_lvl}, {len(calc_stresses)} stress scenario(s) evaluated.",
        [{"macro": macro_lvl, "stress_count": len(calc_stresses)}],
        {"macro_level": macro_lvl, "stress_count": len(calc_stresses)},
        None,
        r_prov,
        [],
    )


def assess_company_frameworks(
    db: Session,
    company_id: UUID,
    payload: FrameworkAssessmentRequest,
) -> FrameworkAssessmentRun:
    """Evaluate applicable principle-inspired checklists and persist append-only results."""
    resolution = sector_template_service.resolve_company_template(
        db, company_id, as_of_date=payload.assessment_date
    )
    if resolution.status != "resolved" or resolution.template is None:
        raise ValidationDomainError(
            resolution.reason or f"Company {company_id} has an unresolved sector classification."
        )

    defn = resolution.template
    assignment_id = resolution.assignment.id if resolution.assignment else None
    period, annuals = _select_eligible_periods(db, company_id, payload)
    security = _resolve_security(db, company_id, payload.security_id)

    items: dict[tuple[str, str], FinancialLineItem] = {}
    ratios: dict[str, RatioResult] = {}
    growths: dict[str, GrowthResult] = {}
    evaluated_t10: set[str] = set()
    failed_t10: set[str] = set()
    t10_refs: dict[str, Any] = {}
    prov_period: dict[str, Any] = {}

    if period is not None:
        items = {(i.statement_type, i.metric_key): i for i in period.line_items}
        for r in db.scalars(
            select(RatioResult).where(RatioResult.financial_period_id == period.id)
        ).all():
            ratios.setdefault(r.ratio_id, r)
        for g in db.scalars(
            select(GrowthResult).where(GrowthResult.current_period_id == period.id)
        ).all():
            growths.setdefault(g.metric_id, g)
        evaluated_t10, failed_t10, t10_refs = _get_t10_scope(db, period)
        prov_period = {
            "financial_period_id": str(period.id),
            "data_source_id": str(period.data_source_id),
            "retrieval_id": str(period.retrieval_id),
            "normalized_record_id": str(period.normalized_record_id),
        }

    annual_by_id = {p.id: p for p in annuals}
    annual_t10_by_id = {p.id: _get_t10_scope(db, p) for p in annuals[:3]}
    selected_basis = (
        period.reporting_basis
        if period is not None
        else (payload.reporting_basis or (annuals[0].reporting_basis if annuals else None))
    )

    all_annual_growths: list[GrowthResult] = []
    if annual_by_id:
        g_stmt = select(GrowthResult).where(
            GrowthResult.company_id == company_id,
            GrowthResult.growth_type == "annual_yoy",
            GrowthResult.current_period_id.in_(annual_by_id.keys()),
            GrowthResult.comparison_period_id.in_(annual_by_id.keys()),
        )
        if selected_basis is not None:
            g_stmt = g_stmt.where(GrowthResult.reporting_basis == selected_basis)
        all_annual_growths = sorted(
            db.scalars(g_stmt).all(),
            key=lambda g: (
                annual_by_id[g.current_period_id].period_end,
                annual_by_id[g.comparison_period_id].period_end,
            ),
            reverse=True,
        )

    valuations: dict[str, ValuationRun] = {}
    v_stmt = select(ValuationRun).where(
        ValuationRun.company_id == company_id,
        ValuationRun.valuation_date <= payload.assessment_date,
        ValuationRun.status == "calculated",
    )
    if security is not None:
        v_stmt = v_stmt.where(ValuationRun.security_id == security.id)
    for v in db.scalars(
        v_stmt.order_by(ValuationRun.valuation_date.desc(), ValuationRun.calculated_at.desc())
    ).all():
        valuations.setdefault(v.method_id, v)

    risk_run = db.scalars(
        select(RiskAssessmentRun)
        .options(joinedload(RiskAssessmentRun.entries))
        .where(
            RiskAssessmentRun.company_id == company_id,
            RiskAssessmentRun.assessment_date <= payload.assessment_date,
        )
        .order_by(RiskAssessmentRun.assessment_date.desc(), RiskAssessmentRun.assessed_at.desc())
    ).first()
    risk_entries = {e.rule_id: e for e in risk_run.entries} if risk_run is not None else {}

    selected_fws = (
        set(payload.framework_ids)
        if payload.framework_ids
        else {fw.framework_id for fw in FRAMEWORK_CATALOGUE}
    )
    now = datetime.now(UTC)

    not_applicable: list[dict[str, Any]] = []
    results: list[FrameworkCriterionResult] = []
    for crit in CRITERION_CATALOGUE:
        if crit.framework_id not in selected_fws:
            continue
        if defn.template_id not in crit.applicable_templates:
            not_applicable.append(
                {
                    "criterion_id": crit.criterion_id,
                    "framework_id": crit.framework_id,
                    "reason": f"Not applicable to template '{defn.template_id}'.",
                }
            )
            continue

        st, exp, ev, mv, unit_val, p_refs, miss = _evaluate_criterion(
            crit,
            db=db,
            template_id=defn.template_id,
            security=security,
            period=period,
            annuals=annuals,
            annual_t10_by_id=annual_t10_by_id,
            items=items,
            ratios=ratios,
            growths=growths,
            all_annual_growths=all_annual_growths,
            valuations=valuations,
            risk_run=risk_run,
            risk_entries=risk_entries,
            evaluated_t10=evaluated_t10,
            failed_t10=failed_t10,
            t10_refs=t10_refs,
            prov_period=prov_period,
        )
        results.append(
            FrameworkCriterionResult(
                company_id=company_id,
                framework_id=crit.framework_id,
                criterion_id=crit.criterion_id,
                criterion_name=crit.name,
                status=st,
                explanation=exp,
                evidence_json=ev,
                metric_values_json=mv,
                period_end=period.period_end if period else None,
                unit=unit_val,
                validation_refs_json=t10_refs if DOMAIN_REQUIRED_RULES[crit.quality_domain] else {},
                provenance_refs_json=p_refs,
                missing_evidence_json=miss,
                catalogue_revision=CATALOGUE_REVISION,
                evaluated_at=now,
            )
        )

    snapshot = {
        "catalogue_version": CATALOGUE_VERSION,
        "catalogue_revision": CATALOGUE_REVISION,
        "template_id": defn.template_id,
        "template_revision": defn.revision,
        "frameworks": [
            {
                "framework_id": fw.framework_id,
                "name": fw.name,
                "disclaimer": fw.disclaimer,
                "description": fw.description,
                "catalogue_version": fw.catalogue_version,
                "revision": fw.revision,
            }
            for fw in FRAMEWORK_CATALOGUE
            if fw.framework_id in selected_fws
        ],
        "criteria": [
            {
                "criterion_id": crit.criterion_id,
                "framework_id": crit.framework_id,
                "name": crit.name,
                "definition": crit.definition,
                "evaluation_logic": crit.evaluation_logic,
                "required_evidence": list(crit.required_evidence),
                "metric_ids": list(crit.metric_ids),
                "applicable_templates": list(crit.applicable_templates),
                "quality_domain": crit.quality_domain,
                "status_interpretation": crit.status_interpretation,
                "limitations": list(crit.limitations),
                "thresholds": CRITERION_THRESHOLDS.get(crit.criterion_id, {}),
            }
            for crit in CRITERION_CATALOGUE
            if crit.framework_id in selected_fws
        ],
    }
    limitations = [
        "Principle-inspired analytical checklists only; no composite investor score or "
        "buy/sell recommendation."
    ]
    if any(p.published_at is None for p in annuals):
        limitations.append(
            "One or more eligible financial periods have unknown published_at and fell back "
            "to period_end <= assessment_date."
        )
    by_fw_counts: dict[str, dict[str, int]] = {}
    for res in results:
        counts = by_fw_counts.setdefault(res.framework_id, {})
        counts[res.status] = counts.get(res.status, 0) + 1

    run = FrameworkAssessmentRun(
        company_id=company_id,
        financial_period_id=period.id if period else None,
        template_assignment_id=assignment_id,
        template_id=defn.template_id,
        template_revision=defn.revision,
        assessment_date=payload.assessment_date,
        catalogue_version=CATALOGUE_VERSION,
        catalogue_revision=CATALOGUE_REVISION,
        catalogue_snapshot_json=snapshot,
        not_applicable_criteria_json=not_applicable,
        summary_json={
            "total_evaluated": len(results),
            "by_status": dict(Counter(r.status for r in results)),
            "by_framework": by_fw_counts,
        },
        limitations_json=limitations,
        created_by=payload.created_by,
        evaluated_at=now,
        results=results,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def get_latest_framework_assessment(db: Session, company_id: UUID) -> FrameworkAssessmentRun:
    """Retrieve the latest append-only framework assessment run for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")
    run = db.scalars(
        select(FrameworkAssessmentRun)
        .options(joinedload(FrameworkAssessmentRun.results))
        .where(FrameworkAssessmentRun.company_id == company_id)
        .order_by(
            FrameworkAssessmentRun.assessment_date.desc(),
            FrameworkAssessmentRun.evaluated_at.desc(),
        )
    ).first()
    if run is None:
        raise NotFoundError(f"No framework assessments found for company {company_id}.")
    return run


def list_framework_assessments(
    db: Session,
    company_id: UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[FrameworkAssessmentRun]:
    """Retrieve historical framework assessment runs for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")
    return list(
        db.scalars(
            select(FrameworkAssessmentRun)
            .where(FrameworkAssessmentRun.company_id == company_id)
            .order_by(
                FrameworkAssessmentRun.assessment_date.desc(),
                FrameworkAssessmentRun.evaluated_at.desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
    )


def get_framework_assessment_by_id(
    db: Session,
    assessment_id: UUID,
) -> FrameworkAssessmentRun:
    """Retrieve a specific framework assessment run with all criterion results."""
    run = db.scalars(
        select(FrameworkAssessmentRun)
        .options(joinedload(FrameworkAssessmentRun.results))
        .where(FrameworkAssessmentRun.id == assessment_id)
    ).first()
    if run is None:
        raise NotFoundError(f"Framework assessment {assessment_id} not found.")
    return run
