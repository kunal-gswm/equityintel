"""Deterministic risk assessment engine and persistent risk register service (T16)."""

import hashlib
import json
from collections import Counter
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.growth.models import GrowthResult
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource
from app.quality import rules as quality_rules
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.risks.catalogue import (
    RISK_CATALOGUE,
    RULE_SET_ID,
    RiskRuleDefinition,
    blocking_rules_for_domain,
)
from app.risks.models import RiskAssessmentRun, RiskRegisterEntry
from app.risks.schemas import (
    AnalystRiskAttestation,
    RiskAssessmentRequest,
    StressAssumptionInput,
)
from app.sector_templates import service as sector_template_service
from app.securities.models import Company, Security
from app.securities.service import NotFoundError, ValidationDomainError
from app.technicals.models import TechnicalIndicatorResult

_ZERO = Decimal("0")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_QUANT = Decimal("0.0001")


def _q(val: Decimal) -> Decimal:
    return val.quantize(_QUANT, rounding=ROUND_HALF_UP)


def _hash_assumptions(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _select_period(
    db: Session,
    company_id: UUID,
    payload: RiskAssessmentRequest,
) -> FinancialPeriod | None:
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
            raise ValidationDomainError(
                f"Financial period {period.id} published_at ({period.published_at.date()}) "
                f"is after assessment_date ({payload.assessment_date})."
            )
        if period.published_at is None and period.period_end > payload.assessment_date:
            raise ValidationDomainError(
                f"Financial period {period.id} period_end ({period.period_end}) "
                f"is after assessment_date ({payload.assessment_date})."
            )
        return period

    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.company_id == company_id)
    )
    if payload.reporting_basis is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == payload.reporting_basis)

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
    if not eligible:
        return None
    if payload.reporting_basis is None:
        for p in eligible:
            if p.reporting_basis == "consolidated":
                return p
    return eligible[0]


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


def _item(
    items: dict[tuple[str, str], FinancialLineItem],
    stmt: str,
    key: str,
) -> FinancialLineItem | None:
    obj = items.get((stmt, key))
    if obj is None or obj.reported_value is None:
        return None
    return obj


def _ev_fact(
    item: FinancialLineItem,
    period: FinancialPeriod,
) -> dict[str, Any]:
    return {
        "fact_type": "reported_fact",
        "statement_type": item.statement_type,
        "metric_key": item.metric_key,
        "value": str(item.reported_value),
        "unit": item.unit,
        "currency": period.currency,
        "period_end": period.period_end.isoformat(),
        "data_source_id": str(item.data_source_id),
        "retrieval_id": str(item.retrieval_id),
    }


def _ev_calc(
    metric_key: str,
    value: Decimal,
    unit: str,
    period: FinancialPeriod,
    *,
    source_kind: str = "derived",
) -> dict[str, Any]:
    return {
        "fact_type": "calculated_metric",
        "source_kind": source_kind,
        "metric_key": metric_key,
        "value": str(_q(value)),
        "unit": unit,
        "currency": period.currency,
        "period_end": period.period_end.isoformat(),
        "data_source_id": str(period.data_source_id),
        "retrieval_id": str(period.retrieval_id),
    }


def _ev_t11_ratio(
    ratio: RatioResult,
    period: FinancialPeriod,
) -> dict[str, Any]:
    return {
        "fact_type": "calculated_metric",
        "source_kind": "t11",
        "ratio_id": ratio.ratio_id,
        "metric_key": ratio.ratio_id,
        "calculation_method": ratio.calculation_method,
        "value": str(ratio.ratio_value),
        "unit": ratio.unit,
        "currency": ratio.currency,
        "period_end": period.period_end.isoformat(),
        "data_source_id": str(period.data_source_id),
        "retrieval_id": str(period.retrieval_id),
    }


def _evaluate_analyst_rule(
    rule: RiskRuleDefinition,
    attestations: list[AnalystRiskAttestation],
    field_name: str,
) -> tuple[str, str, str, list[dict[str, Any]], list[str], str | None]:
    if not attestations:
        return (
            "missing_evidence",
            "unknown",
            "unknown",
            [],
            [f"assumptions.{field_name}"],
            f"No explicit {field_name} provided; missing evidence is not absence of risk.",
        )

    rank = {"low": 1, "medium": 2, "high": 3}
    inv_rank = {1: "low", 2: "medium", 3: "high"}
    max_l = max(rank[a.likelihood] for a in attestations)
    max_i = max(rank[a.impact] for a in attestations)
    evidence = [
        {
            "fact_type": "analyst_assumption",
            "title": a.title or rule.title,
            "description": a.description,
            "likelihood": a.likelihood,
            "impact": a.impact,
            "source_reference": a.source_reference,
        }
        for a in attestations
    ]
    return "assessed", inv_rank[max_l], inv_rank[max_i], evidence, [], None


def _evaluate_market_rule(
    db: Session,
    security: Security | None,
    assessment_date: date,
) -> tuple[str, str, str, list[dict[str, Any]], list[str], date | None, dict[str, Any], str | None]:
    if security is None:
        return (
            "missing_evidence",
            "unknown",
            "unknown",
            [],
            ["security_id"],
            None,
            {},
            "No unique active EQUITY security resolved for market-risk assessment.",
        )

    policy_used = "split_bonus_adjusted"
    bars = list(
        db.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.security_id == security.id,
                MarketObservation.adjustment_policy == "split_bonus_adjusted",
                MarketObservation.trading_date <= assessment_date,
            )
            .order_by(MarketObservation.trading_date.asc())
        ).all()
    )
    if len(bars) < 20:
        unadj = list(
            db.scalars(
                select(MarketObservation)
                .where(
                    MarketObservation.security_id == security.id,
                    MarketObservation.adjustment_policy == "unadjusted",
                    MarketObservation.trading_date <= assessment_date,
                )
                .order_by(MarketObservation.trading_date.asc())
            ).all()
        )
        if len(unadj) >= 20:
            bars = unadj
            policy_used = "unadjusted"

    if len(bars) < 20:
        return (
            "missing_evidence",
            "unknown",
            "unknown",
            [],
            ["market_observations(>=20 sessions)"],
            bars[-1].trading_date if bars else None,
            {"security_id": str(security.id)},
            f"Only {len(bars)} market observations available (< 20 required).",
        )

    window = bars[-252:]
    peak = window[0].close
    max_dd = _ZERO
    for bar in window:
        if bar.close > peak:
            peak = bar.close
        if peak > _ZERO:
            dd = ((peak - bar.close) / peak) * _HUNDRED
            if dd > max_dd:
                max_dd = dd

    latest = window[-1]
    atr_row = db.scalars(
        select(TechnicalIndicatorResult)
        .where(
            TechnicalIndicatorResult.security_id == security.id,
            TechnicalIndicatorResult.indicator_id == "atr",
            TechnicalIndicatorResult.trading_date <= assessment_date,
            TechnicalIndicatorResult.status == "calculated",
        )
        .order_by(TechnicalIndicatorResult.trading_date.desc())
    ).first()

    if max_dd >= Decimal("30"):
        lvl = "high"
    elif max_dd >= Decimal("15"):
        lvl = "medium"
    else:
        lvl = "low"

    evidence: list[dict[str, Any]] = [
        {
            "fact_type": "calculated_metric",
            "metric_key": "max_drawdown_pct",
            "value": str(_q(max_dd)),
            "unit": "percentage",
            "adjustment_policy": policy_used,
            "observation_count": len(window),
            "price_date": latest.trading_date.isoformat(),
            "data_source_id": str(latest.data_source_id),
            "retrieval_id": str(latest.retrieval_id),
        }
    ]
    if atr_row is not None and atr_row.value is not None:
        evidence.append(
            {
                "fact_type": "calculated_metric",
                "metric_key": "atr",
                "value": str(_q(atr_row.value)),
                "unit": atr_row.unit,
                "price_date": atr_row.trading_date.isoformat(),
            }
        )

    prov_refs = {
        "security_id": str(security.id),
        "adjustment_policy": policy_used,
        "data_source_id": str(latest.data_source_id),
        "retrieval_id": str(latest.retrieval_id),
    }
    return "assessed", lvl, lvl, evidence, [], latest.trading_date, prov_refs, None


def _evaluate_financial_rule(
    rule: RiskRuleDefinition,
    period: FinancialPeriod,
    items: dict[tuple[str, str], FinancialLineItem],
    ratios: dict[str, RatioResult],
    growths: dict[str, GrowthResult],
) -> tuple[str, str, str, list[dict[str, Any]], list[str], str | None]:
    """Evaluate a single sector-applicable financial/credit/business/liquidity rule."""
    rid = rule.rule_id
    ev: list[dict[str, Any]] = []

    if rid == "RISK_FIN_HIGH_LEVERAGE":
        ratio = ratios.get("debt_to_equity")
        if ratio is None or ratio.status != "calculated" or ratio.ratio_value is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["ratio.debt_to_equity"],
                "Missing or non-calculable canonical T11 ratio 'debt_to_equity'.",
            )
        ev.append(_ev_t11_ratio(ratio, period))
        dte = ratio.ratio_value
        if dte < _ZERO:
            return "assessed", "high", "high", ev, [], "Negative debt_to_equity (negative equity)."
        if dte > Decimal("2.0"):
            return "assessed", "high", "high", ev, [], None
        if dte > Decimal("1.0"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_FIN_LOW_INTEREST_COVERAGE":
        ratio = ratios.get("interest_coverage")
        if ratio is None or ratio.status != "calculated" or ratio.ratio_value is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["ratio.interest_coverage"],
                "Missing or non-calculable canonical T11 ratio 'interest_coverage'.",
            )
        ev.append(_ev_t11_ratio(ratio, period))
        ic = ratio.ratio_value
        if ic < Decimal("1.5"):
            return "assessed", "high", "high", ev, [], None
        if ic < Decimal("3.0"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_FIN_CASH_FLOW_WEAKNESS":
        ocf = _item(items, "cash_flow", "operating_cash_flow")
        if ocf is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["cash_flow.operating_cash_flow"],
                "Missing operating_cash_flow.",
            )
        ev.append(_ev_fact(ocf, period))
        assert ocf.reported_value is not None
        capex = _item(items, "cash_flow", "capital_expenditure")
        if ocf.reported_value <= _ZERO:
            return "assessed", "high", "high", ev, [], "Non-positive operating_cash_flow."
        if capex is not None and capex.reported_value is not None:
            ev.append(_ev_fact(capex, period))
            fcf = ocf.reported_value - abs(capex.reported_value)
            ev.append(_ev_calc("free_cash_flow", fcf, ocf.unit, period))
            if fcf < _ZERO:
                return "assessed", "medium", "medium", ev, [], "Negative free cash flow."
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_LIQ_WORKING_CAPITAL_PRESSURE":
        ratio = ratios.get("current_ratio")
        if ratio is None or ratio.status != "calculated" or ratio.ratio_value is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["ratio.current_ratio"],
                "Missing or non-calculable canonical T11 ratio 'current_ratio'.",
            )
        ev.append(_ev_t11_ratio(ratio, period))
        cr = ratio.ratio_value
        if cr < Decimal("1.0"):
            return "assessed", "high", "high", ev, [], None
        if cr < Decimal("1.25"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_BUS_REVENUE_AND_EARNINGS_DECLINE":
        rev_g = growths.get("revenue_growth")
        pat_g = growths.get("net_profit_growth")
        if (
            rev_g is None
            or rev_g.status != "calculated"
            or rev_g.growth_pct is None
            or pat_g is None
            or pat_g.status != "calculated"
            or pat_g.growth_pct is None
        ):
            miss = []
            if rev_g is None or rev_g.growth_pct is None:
                miss.append("growth.revenue_growth")
            if pat_g is None or pat_g.growth_pct is None:
                miss.append("growth.net_profit_growth")
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                miss,
                "Missing T12 revenue_growth or net_profit_growth.",
            )
        ev.extend(
            [
                _ev_calc(
                    "revenue_growth",
                    rev_g.growth_pct,
                    "percentage",
                    period,
                    source_kind="t12",
                ),
                _ev_calc(
                    "net_profit_growth", pat_g.growth_pct, "percentage", period, source_kind="t12"
                ),
            ]
        )
        if rev_g.growth_pct < _ZERO and pat_g.growth_pct < _ZERO:
            return "assessed", "high", "high", ev, [], None
        if rev_g.growth_pct < Decimal("-10") or pat_g.growth_pct < Decimal("-10"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_BUS_MARGIN_COMPRESSION":
        ratio = ratios.get("operating_profit_margin")
        if ratio is None or ratio.status != "calculated" or ratio.ratio_value is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["ratio.operating_profit_margin"],
                "Missing or non-calculable canonical T11 ratio 'operating_profit_margin'.",
            )
        ev.append(_ev_t11_ratio(ratio, period))
        opm = ratio.ratio_value
        if opm < _ZERO:
            return "assessed", "high", "high", ev, [], None
        if opm < Decimal("0.05"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_CRD_ASSET_QUALITY_NPA":
        gnpa = _item(items, "balance_sheet", "gross_npa")
        nnpa = _item(items, "balance_sheet", "net_npa")
        if gnpa is None or nnpa is None:
            miss = [
                f"balance_sheet.{k}"
                for k, v in (("gross_npa", gnpa), ("net_npa", nnpa))
                if v is None
            ]
            return "missing_evidence", "unknown", "unknown", [], miss, "Missing GNPA or NNPA."
        ev.extend([_ev_fact(gnpa, period), _ev_fact(nnpa, period)])
        assert gnpa.reported_value is not None and nnpa.reported_value is not None
        if gnpa.reported_value >= Decimal("5.0") or nnpa.reported_value >= Decimal("2.0"):
            return "assessed", "high", "high", ev, [], None
        if gnpa.reported_value >= Decimal("2.5") or nnpa.reported_value >= Decimal("1.0"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_CRD_CAPITAL_ADEQUACY":
        crar = _item(items, "balance_sheet", "capital_adequacy_ratio")
        if crar is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["balance_sheet.capital_adequacy_ratio"],
                "Missing capital_adequacy_ratio.",
            )
        ev.append(_ev_fact(crar, period))
        assert crar.reported_value is not None
        if crar.reported_value < Decimal("12.0"):
            return "assessed", "high", "high", ev, [], None
        if crar.reported_value < Decimal("15.0"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    if rid == "RISK_CRD_PROVISION_COVERAGE":
        pcr = _item(items, "balance_sheet", "provision_coverage_ratio")
        if pcr is None:
            return (
                "missing_evidence",
                "unknown",
                "unknown",
                [],
                ["balance_sheet.provision_coverage_ratio"],
                "Missing provision_coverage_ratio.",
            )
        ev.append(_ev_fact(pcr, period))
        assert pcr.reported_value is not None
        if pcr.reported_value < Decimal("50.0"):
            return "assessed", "high", "high", ev, [], None
        if pcr.reported_value < Decimal("70.0"):
            return "assessed", "medium", "medium", ev, [], None
        return "assessed", "low", "low", ev, [], None

    # RISK_LIQ_LENDER_FUNDING_AND_ROA
    roa_ratio = ratios.get("roa")
    if roa_ratio is None or roa_ratio.status != "calculated" or roa_ratio.ratio_value is None:
        return (
            "missing_evidence",
            "unknown",
            "unknown",
            [],
            ["ratio.roa"],
            "Missing or non-calculable canonical T11 ratio 'roa'.",
        )
    ev.append(_ev_t11_ratio(roa_ratio, period))
    dep_g = _item(items, "balance_sheet", "deposit_growth")
    loan_g = _item(items, "balance_sheet", "loan_book_growth")
    if dep_g is not None:
        ev.append(_ev_fact(dep_g, period))
    if loan_g is not None:
        ev.append(_ev_fact(loan_g, period))
    if roa_ratio.ratio_value < Decimal("0.005"):
        return "assessed", "high", "high", ev, [], None
    if roa_ratio.ratio_value < Decimal("0.01"):
        return "assessed", "medium", "medium", ev, [], None
    return "assessed", "low", "low", ev, [], None


def _domain_blockers(quality_domain: str, failed_t10_errors: set[str]) -> list[str]:
    return [r for r in blocking_rules_for_domain(quality_domain) if r in failed_t10_errors]


def _missing_coverage(quality_domain: str, evaluated_t10_rules: set[str]) -> list[str]:
    return [r for r in blocking_rules_for_domain(quality_domain) if r not in evaluated_t10_rules]


def _stress_quality_limitation(
    quality_domain: str,
    failed_t10_errors: set[str],
    evaluated_t10_rules: set[str],
) -> str | None:
    blockers = _domain_blockers(quality_domain, failed_t10_errors)
    if blockers:
        return f"Blocked by T10: {', '.join(blockers)}"
    missing = _missing_coverage(quality_domain, evaluated_t10_rules)
    if missing:
        return f"Incomplete T10 coverage; missing rules: {', '.join(missing)}"
    return None


def _evaluate_stress_assumptions(
    stress_inputs: list[StressAssumptionInput],
    period: FinancialPeriod | None,
    items: dict[tuple[str, str], FinancialLineItem],
    failed_t10_errors: set[str],
    evaluated_t10_rules: set[str],
) -> list[dict[str, Any]]:
    """Evaluate explicit user-supplied stress assumptions without modifying T15 valuations."""
    results: list[dict[str, Any]] = []
    for s in stress_inputs:
        if period is None:
            results.append(
                {
                    "stress_type": s.stress_type,
                    "shock_value": str(s.shock_value),
                    "rationale": s.rationale,
                    "source_or_assumption": "analyst_assumption",
                    "status": "missing_evidence",
                    "limitations": ["No eligible financial period available."],
                }
            )
            continue

        if s.stress_type == "revenue_decline":
            lim = _stress_quality_limitation(
                "income_statement", failed_t10_errors, evaluated_t10_rules
            )
            rev = _item(items, "income_statement", "revenue_from_operations")
            if lim:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "revenue_from_operations",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "unable_to_assess",
                        "limitations": [lim],
                    }
                )
            elif rev is None or rev.reported_value is None:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "revenue_from_operations",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "missing_evidence",
                        "limitations": ["Missing revenue_from_operations."],
                    }
                )
            else:
                stressed = _q(rev.reported_value * (_ONE + s.shock_value))
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "revenue_from_operations",
                        "base_value": str(rev.reported_value),
                        "shock_value": str(s.shock_value),
                        "unit": rev.unit,
                        "source_or_assumption": "analyst_assumption",
                        "status": "calculated",
                        "stressed_value": str(stressed),
                        "limitations": ["Single-period static revenue shock."],
                    }
                )
        elif s.stress_type == "operating_margin_compression":
            lim = _stress_quality_limitation(
                "income_statement", failed_t10_errors, evaluated_t10_rules
            )
            rev = _item(items, "income_statement", "revenue_from_operations")
            ebit = _item(items, "income_statement", "ebit")
            if lim:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "operating_profit_margin",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "unable_to_assess",
                        "limitations": [lim],
                    }
                )
            elif rev is None or ebit is None or rev.reported_value in (None, _ZERO):
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "operating_profit_margin",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "missing_evidence",
                        "limitations": ["Missing or zero revenue/EBIT."],
                    }
                )
            else:
                assert ebit.reported_value is not None and rev.reported_value is not None
                base_m = ebit.reported_value / rev.reported_value
                st_m = base_m + s.shock_value
                st_ebit = _q(rev.reported_value * st_m)
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "operating_profit_margin",
                        "base_value": str(_q(base_m)),
                        "shock_value": str(s.shock_value),
                        "unit": "ratio",
                        "source_or_assumption": "analyst_assumption",
                        "status": "calculated",
                        "stressed_margin": str(_q(st_m)),
                        "stressed_ebit": str(st_ebit),
                        "limitations": ["Assumes constant revenue under margin compression."],
                    }
                )
        elif s.stress_type == "higher_borrowing_costs":
            lim = _stress_quality_limitation(
                "income_statement", failed_t10_errors, evaluated_t10_rules
            )
            fin = _item(items, "income_statement", "finance_costs")
            ebit = _item(items, "income_statement", "ebit")
            if lim:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "finance_costs",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "unable_to_assess",
                        "limitations": [lim],
                    }
                )
            elif fin is None or fin.reported_value is None:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "finance_costs",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "missing_evidence",
                        "limitations": ["Missing finance_costs."],
                    }
                )
            else:
                st_fin = _q(fin.reported_value * (_ONE + s.shock_value))
                st_ic = (
                    str(_q(ebit.reported_value / st_fin))
                    if (ebit is not None and ebit.reported_value is not None and st_fin > _ZERO)
                    else None
                )
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "finance_costs",
                        "base_value": str(fin.reported_value),
                        "shock_value": str(s.shock_value),
                        "unit": fin.unit,
                        "source_or_assumption": "analyst_assumption",
                        "status": "calculated",
                        "stressed_finance_costs": str(st_fin),
                        "stressed_interest_coverage": st_ic,
                        "limitations": ["Static borrowing-cost shock."],
                    }
                )
        elif s.stress_type == "increased_credit_losses":
            lim = _stress_quality_limitation(
                "balance_sheet", failed_t10_errors, evaluated_t10_rules
            )
            nnpa = _item(items, "balance_sheet", "net_npa")
            if lim:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "net_npa",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "unable_to_assess",
                        "limitations": [lim],
                    }
                )
            elif nnpa is None or nnpa.reported_value is None:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "net_npa",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "missing_evidence",
                        "limitations": ["Missing net_npa."],
                    }
                )
            else:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "net_npa",
                        "base_value": str(nnpa.reported_value),
                        "shock_value": str(s.shock_value),
                        "unit": nnpa.unit,
                        "source_or_assumption": "analyst_assumption",
                        "status": "calculated",
                        "stressed_net_npa": str(_q(nnpa.reported_value + s.shock_value)),
                        "limitations": ["Additive percentage-point stress on net_npa."],
                    }
                )
        else:  # reduced_liquidity
            lim = _stress_quality_limitation(
                "balance_sheet", failed_t10_errors, evaluated_t10_rules
            )
            cash = _item(items, "balance_sheet", "cash_and_equivalents")
            if lim:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "cash_and_equivalents",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "unable_to_assess",
                        "limitations": [lim],
                    }
                )
            elif cash is None or cash.reported_value is None:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "cash_and_equivalents",
                        "shock_value": str(s.shock_value),
                        "rationale": s.rationale,
                        "source_or_assumption": "analyst_assumption",
                        "status": "missing_evidence",
                        "limitations": ["Missing cash_and_equivalents."],
                    }
                )
            else:
                results.append(
                    {
                        "stress_type": s.stress_type,
                        "input_metric": "cash_and_equivalents",
                        "base_value": str(cash.reported_value),
                        "shock_value": str(s.shock_value),
                        "unit": cash.unit,
                        "source_or_assumption": "analyst_assumption",
                        "status": "calculated",
                        "stressed_cash_and_equivalents": str(
                            _q(cash.reported_value * (_ONE + s.shock_value))
                        ),
                        "limitations": ["Static cash-balance shock."],
                    }
                )
    return results


def assess_company_risks(
    db: Session,
    company_id: UUID,
    payload: RiskAssessmentRequest,
) -> RiskAssessmentRun:
    """Execute a deterministic, sector-aware risk assessment and persist append-only records."""
    resolution = sector_template_service.resolve_company_template(
        db, company_id, as_of_date=payload.assessment_date
    )
    if resolution.status != "resolved" or resolution.template is None:
        raise ValidationDomainError(
            resolution.reason or f"Company {company_id} has an unresolved sector classification."
        )

    defn = resolution.template
    assignment_id = resolution.assignment.id if resolution.assignment else None
    period = _select_period(db, company_id, payload)
    security = _resolve_security(db, company_id, payload.security_id)

    items: dict[tuple[str, str], FinancialLineItem] = {}
    ratios: dict[str, RatioResult] = {}
    growths: dict[str, GrowthResult] = {}
    failed_t10_errors: set[str] = set()
    evaluated_t10_rules: set[str] = set()
    t10_warnings: list[str] = []
    validation_refs: dict[str, Any] = {
        "rules": [],
        "evaluated_rules": [],
        "missing_rules_by_domain": {},
    }
    source_licensing: str | None = None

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
        for v in validations:
            evaluated_t10_rules.add(v.rule_id)
            validation_refs["rules"].append(
                {"rule_id": v.rule_id, "status": v.status, "severity": v.severity}
            )
            if v.status == "failed":
                if v.severity == "error":
                    failed_t10_errors.add(v.rule_id)
                else:
                    t10_warnings.append(f"{v.rule_id}: {v.explanation}")
        validation_refs["evaluated_rules"] = sorted(evaluated_t10_rules)
        for dom in ("income_statement", "balance_sheet", "cash_flow", "mixed", "governance"):
            miss_dom = _missing_coverage(dom, evaluated_t10_rules)
            if miss_dom:
                validation_refs["missing_rules_by_domain"][dom] = miss_dom
        src = db.get(DataSource, period.data_source_id)
        source_licensing = src.licensing_status if src else None

    stress_results = _evaluate_stress_assumptions(
        payload.stress_assumptions, period, items, failed_t10_errors, evaluated_t10_rules
    )

    assumptions_snapshot = payload.model_dump(mode="json")
    now = datetime.now(UTC)
    run = RiskAssessmentRun(
        company_id=company_id,
        security_id=security.id if security else None,
        financial_period_id=period.id if period else None,
        template_assignment_id=assignment_id,
        template_id=defn.template_id,
        template_revision=defn.revision,
        assessment_date=payload.assessment_date,
        rule_set_id=RULE_SET_ID,
        assumptions_json=assumptions_snapshot,
        assumption_hash=_hash_assumptions(assumptions_snapshot),
        stress_results_json=stress_results,
        validation_refs_json=validation_refs,
        summary_json={},
        limitations_json=[
            "No composite risk score is generated; likelihood and impact are separate."
        ],
        created_by=payload.created_by,
        assessed_at=now,
    )

    entries: list[RiskRegisterEntry] = []
    for rule in RISK_CATALOGUE:
        if rule.sector_applicability not in ("all", defn.template_id):
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status="not_applicable",
                    likelihood="unknown",
                    impact="unknown",
                    evidence_json=[],
                    provenance_refs_json={},
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=[],
                    rule_set_id=RULE_SET_ID,
                    explanation=f"Not applicable to template '{defn.template_id}'.",
                    assessed_at=now,
                )
            )
            continue

        if rule.rule_id == "RISK_GOV_CONCENTRATION_AND_RELATED_PARTY":
            st, lk, imp, ev, miss, exp = _evaluate_analyst_rule(
                rule, payload.governance_findings, "governance_findings"
            )
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status=st,
                    likelihood=lk,
                    impact=imp,
                    evidence_json=ev,
                    provenance_refs_json={},
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=miss,
                    rule_set_id=RULE_SET_ID,
                    explanation=exp,
                    assessed_at=now,
                )
            )
            continue

        if rule.rule_id == "RISK_MAC_RATE_FX_COMMODITY":
            st, lk, imp, ev, miss, exp = _evaluate_analyst_rule(
                rule, payload.macro_exposures, "macro_exposures"
            )
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status=st,
                    likelihood=lk,
                    impact=imp,
                    evidence_json=ev,
                    provenance_refs_json={},
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=miss,
                    rule_set_id=RULE_SET_ID,
                    explanation=exp,
                    assessed_at=now,
                )
            )
            continue

        if rule.rule_id == "RISK_MKT_DRAWDOWN_AND_VOLATILITY":
            st, lk, imp, ev, miss, p_dt, p_refs, exp = _evaluate_market_rule(
                db, security, payload.assessment_date
            )
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status=st,
                    likelihood=lk,
                    impact=imp,
                    evidence_json=ev,
                    evidence_price_date=p_dt,
                    provenance_refs_json=p_refs,
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=miss,
                    rule_set_id=RULE_SET_ID,
                    explanation=exp,
                    assessed_at=now,
                )
            )
            continue

        if period is None:
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status="missing_evidence",
                    likelihood="unknown",
                    impact="unknown",
                    evidence_json=[],
                    provenance_refs_json={},
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=["financial_period"],
                    rule_set_id=RULE_SET_ID,
                    explanation="No eligible financial period <= assessment_date.",
                    assessed_at=now,
                )
            )
            continue

        prov_period = {
            "financial_period_id": str(period.id),
            "data_source_id": str(period.data_source_id),
            "retrieval_id": str(period.retrieval_id),
            "normalized_record_id": str(period.normalized_record_id),
        }

        if rule.rule_id == "RISK_GOV_DISCLOSURE_AND_QUALITY":
            missing_gov = _missing_coverage("governance", evaluated_t10_rules)
            notes: list[str] = []
            if missing_gov:
                gov_status, lk, imp = "unable_to_assess", "unknown", "unknown"
                gov_miss = [f"quality.{r}" for r in missing_gov]
                notes.append(
                    "Incomplete T10 validation coverage; missing required rules: "
                    f"{', '.join(missing_gov)}."
                )
                if failed_t10_errors:
                    notes.append(
                        f"Known T10 error failures: {', '.join(sorted(failed_t10_errors))}."
                    )
                if source_licensing == "prohibited":
                    notes.append("Source licensing_status is 'prohibited'.")
            elif failed_t10_errors or source_licensing == "prohibited":
                gov_status, lk, imp = "assessed", "high", "high"
                gov_miss = []
            elif period.published_at is None or source_licensing in ("unknown", "restricted"):
                gov_status, lk, imp = "assessed", "medium", "medium"
                gov_miss = []
            else:
                gov_status, lk, imp = "assessed", "low", "low"
                gov_miss = []
            notes.extend(t10_warnings)
            gov_exp = "; ".join(notes) if notes else None
            ev = [
                {
                    "fact_type": "calculated_metric",
                    "metric_key": "t10_error_failures",
                    "value": str(len(failed_t10_errors)),
                    "failed_rules": sorted(failed_t10_errors),
                    "unit": "count",
                    "licensing_status": source_licensing,
                    "has_unknown_publication_date": period.published_at is None,
                    "period_end": period.period_end.isoformat(),
                }
            ]
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status=gov_status,
                    likelihood=lk,
                    impact=imp,
                    evidence_json=ev,
                    evidence_period_end=period.period_end,
                    provenance_refs_json=prov_period,
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=gov_miss,
                    rule_set_id=RULE_SET_ID,
                    explanation=gov_exp,
                    assessed_at=now,
                )
            )
            continue

        blockers = _domain_blockers(rule.quality_domain, failed_t10_errors)
        missing_cov = _missing_coverage(rule.quality_domain, evaluated_t10_rules)
        if blockers or missing_cov:
            exp_msg = (
                f"Blocked by failed T10 rules: {', '.join(blockers)}."
                if blockers
                else (
                    "Incomplete T10 validation coverage; missing required rules: "
                    f"{', '.join(missing_cov)}."
                )
            )
            entries.append(
                RiskRegisterEntry(
                    company_id=company_id,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    title=rule.title,
                    description=rule.description,
                    sector_applicability=rule.sector_applicability,
                    assessment_status="unable_to_assess",
                    likelihood="unknown",
                    impact="unknown",
                    evidence_json=[],
                    evidence_period_end=period.period_end,
                    provenance_refs_json=prov_period,
                    monitoring_indicators_json=list(rule.monitoring_indicators),
                    trigger_conditions=rule.trigger_conditions,
                    stress_assumptions_json=[],
                    missing_evidence_json=[f"quality.{r}" for r in missing_cov],
                    rule_set_id=RULE_SET_ID,
                    explanation=exp_msg,
                    assessed_at=now,
                )
            )
            continue

        st, lk, imp, ev, miss, exp = _evaluate_financial_rule(
            rule, period, items, ratios, growths
        )
        entries.append(
            RiskRegisterEntry(
                company_id=company_id,
                rule_id=rule.rule_id,
                category=rule.category,
                title=rule.title,
                description=rule.description,
                sector_applicability=rule.sector_applicability,
                assessment_status=st,
                likelihood=lk,
                impact=imp,
                evidence_json=ev,
                evidence_period_end=period.period_end,
                provenance_refs_json=prov_period,
                monitoring_indicators_json=list(rule.monitoring_indicators),
                trigger_conditions=rule.trigger_conditions,
                stress_assumptions_json=stress_results if st == "assessed" else [],
                missing_evidence_json=miss,
                rule_set_id=RULE_SET_ID,
                explanation=exp,
                assessed_at=now,
            )
        )

    run.entries = entries
    run.summary_json = {
        "total_rules": len(entries),
        "by_status": dict(Counter(e.assessment_status for e in entries)),
        "by_likelihood": dict(Counter(e.likelihood for e in entries)),
        "by_impact": dict(Counter(e.impact for e in entries)),
    }
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def get_company_risk_register(
    db: Session,
    company_id: UUID,
    *,
    assessment_run_id: UUID | None = None,
    category: str | None = None,
    assessment_status: str | None = None,
    likelihood: str | None = None,
    impact: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[RiskRegisterEntry]:
    """Retrieve risk register entries for the latest (or specified) assessment run."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")

    run_id = assessment_run_id
    if run_id is None:
        latest = db.scalars(
            select(RiskAssessmentRun)
            .where(RiskAssessmentRun.company_id == company_id)
            .order_by(
                RiskAssessmentRun.assessment_date.desc(),
                RiskAssessmentRun.assessed_at.desc(),
            )
        ).first()
        if latest is None:
            return []
        run_id = latest.id

    stmt = select(RiskRegisterEntry).where(
        RiskRegisterEntry.company_id == company_id,
        RiskRegisterEntry.assessment_run_id == run_id,
    )
    if category is not None:
        stmt = stmt.where(RiskRegisterEntry.category == category)
    if assessment_status is not None:
        stmt = stmt.where(RiskRegisterEntry.assessment_status == assessment_status)
    if likelihood is not None:
        stmt = stmt.where(RiskRegisterEntry.likelihood == likelihood)
    if impact is not None:
        stmt = stmt.where(RiskRegisterEntry.impact == impact)

    return list(
        db.scalars(
            stmt.order_by(RiskRegisterEntry.category.asc(), RiskRegisterEntry.rule_id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )


def get_risk_entry(db: Session, risk_id: UUID) -> RiskRegisterEntry:
    """Retrieve a single RiskRegisterEntry by ID."""
    entry = db.get(RiskRegisterEntry, risk_id)
    if entry is None:
        raise NotFoundError(f"Risk register entry {risk_id} not found.")
    return entry


def list_company_risk_history(
    db: Session,
    company_id: UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[RiskAssessmentRun]:
    """Retrieve append-only historical risk assessment runs for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")
    return list(
        db.scalars(
            select(RiskAssessmentRun)
            .where(RiskAssessmentRun.company_id == company_id)
            .order_by(
                RiskAssessmentRun.assessment_date.desc(),
                RiskAssessmentRun.assessed_at.desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
    )
