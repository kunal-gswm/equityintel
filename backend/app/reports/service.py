"""Deterministic non-AI structured research report generation service (T18)."""

import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialPeriod
from app.frameworks.models import FrameworkAssessmentRun
from app.growth.models import GrowthResult
from app.market_data.models import MarketObservation
from app.quality import rules as quality_rules
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.reports.models import ResearchReportRun, ResearchReportSection
from app.reports.reproducibility import (
    build_reproducibility_manifest,
    canonical_json,
    compute_reproducibility_hash,
    verify_report_reproducibility,
)
from app.reports.schemas import ResearchReportGenerateRequest
from app.risks.models import RiskAssessmentRun
from app.sector_templates import service as sector_template_service
from app.securities.models import Company, Security
from app.securities.service import NotFoundError, ValidationDomainError
from app.technicals.models import TechnicalIndicatorResult
from app.valuations.models import ValuationRun

REPORT_CATALOGUE_VERSION = "research_report.v1"
REPORT_CATALOGUE_REVISION = "1.0.0"
DISCLAIMER_TEXT = (
    "Informational research only. This non-AI report is generated deterministically from "
    "persisted company filings, market data, and explicit analyst assumptions. It is not "
    "personalized investment advice or a solicitation to buy or sell any security."
)


def _claim(
    *,
    claim_type: str,
    label: str,
    statement: str,
    value: Any = None,
    unit: str | None = None,
    period_or_date: str | None = None,
    source_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "claim_type": claim_type,
        "label": label,
        "statement": statement,
        "value": value,
        "unit": unit,
        "period_or_date": period_or_date,
        "source_ref": source_ref or {},
    }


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


def _select_eligible_periods(
    db: Session,
    company_id: UUID,
    payload: ResearchReportGenerateRequest,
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
        if period.published_at is not None and period.published_at.date() > payload.as_of_date:
            raise ValidationDomainError("Selected period published_at is after as_of_date.")
        if period.published_at is None and period.period_end > payload.as_of_date:
            raise ValidationDomainError("Selected period period_end is after as_of_date.")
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
        if (p.published_at is not None and p.published_at.date() <= payload.as_of_date)
        or (p.published_at is None and p.period_end <= payload.as_of_date)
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


def _get_t10_scope(db: Session, period: FinancialPeriod) -> dict[str, Any]:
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
    failed_errors = [
        v.rule_id for v in validations if v.status == "failed" and v.severity == "error"
    ]
    warnings = [
        v.rule_id
        for v in validations
        if (v.status == "failed" and v.severity == "warning") or v.severity == "warning"
    ]
    return {
        "period_id": str(period.id),
        "rule_set_id": quality_rules.RULE_SET_ID,
        "evaluated_count": len(validations),
        "failed_error_rules": failed_errors,
        "warning_rules": warnings,
        "rules": [
            {"rule_id": v.rule_id, "status": v.status, "severity": v.severity} for v in validations
        ],
    }


def _append_analyst_note(
    claims: list[dict[str, Any]],
    structured: dict[str, Any],
    notes: dict[str, str],
    section_key: str,
) -> None:
    note = notes.get(section_key)
    if note and note.strip():
        clean = note.strip()
        structured["analyst_note"] = clean
        claims.append(
            _claim(
                claim_type="analyst_assumption",
                label=f"{section_key}.analyst_note",
                statement=clean,
                value=clean,
                source_ref={"attribution": "analyst_request_note"},
            )
        )


def generate_research_report(
    db: Session,
    company_id: UUID,
    payload: ResearchReportGenerateRequest,
) -> ResearchReportRun:
    """Generate and persist a deterministic non-AI structured research report (T18)."""
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"Company {company_id} not found.")

    if payload.parent_run_id is not None:
        parent_run = db.get(ResearchReportRun, payload.parent_run_id)
        if parent_run is None:
            raise NotFoundError(f"Parent research report {payload.parent_run_id} not found.")
        if parent_run.company_id != company_id:
            raise ValidationDomainError(
                f"Parent research report {payload.parent_run_id} does not belong to company "
                f"{company_id}."
            )

    resolution = sector_template_service.resolve_company_template(
        db, company_id, as_of_date=payload.as_of_date
    )
    if resolution.status != "resolved" or resolution.template is None:
        raise ValidationDomainError(
            resolution.reason or f"Company {company_id} has an unresolved sector classification."
        )
    defn = resolution.template
    assignment_id = resolution.assignment.id if resolution.assignment else None

    security = _resolve_security(db, company_id, payload.security_id)
    period, annuals = _select_eligible_periods(db, company_id, payload)
    selected_basis = (
        period.reporting_basis
        if period is not None
        else (payload.reporting_basis or (annuals[0].reporting_basis if annuals else None))
    )

    limitations: list[str] = [
        "Non-AI deterministic report; no LLM synthesis, buy/sell rating, or price target.",
    ]
    if any(p.published_at is None for p in annuals) or (
        period is not None and period.published_at is None
    ):
        limitations.append(
            "One or more financial periods have unknown published_at and used "
            "period_end <= as_of_date fallback."
        )

    # 1. Financial, Quality, Ratios, Growth
    t10_summary: dict[str, Any] = {}
    ratios: list[RatioResult] = []
    growths: list[GrowthResult] = []
    if period is not None:
        t10_summary = _get_t10_scope(db, period)
        ratios = list(
            db.scalars(
                select(RatioResult)
                .where(RatioResult.financial_period_id == period.id)
                .order_by(RatioResult.ratio_id.asc())
            ).all()
        )
        eligible_annual_ids = {p.id for p in annuals}
        g_stmt = select(GrowthResult).where(
            GrowthResult.company_id == company_id,
            GrowthResult.current_period_id == period.id,
        )
        if selected_basis is not None:
            g_stmt = g_stmt.where(GrowthResult.reporting_basis == selected_basis)
        raw_growths = list(db.scalars(g_stmt.order_by(GrowthResult.metric_id.asc())).all())
        if eligible_annual_ids and period.reporting_frequency == "annual":
            growths = [
                g
                for g in raw_growths
                if g.comparison_period_id is None or g.comparison_period_id in eligible_annual_ids
            ]
        else:
            growths = raw_growths

    # 2. Market & Technicals (security-scoped)
    latest_obs: MarketObservation | None = None
    technicals: list[TechnicalIndicatorResult] = []
    if security is not None:
        latest_obs = db.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.security_id == security.id,
                MarketObservation.adjustment_policy == "unadjusted",
                MarketObservation.trading_date <= payload.as_of_date,
            )
            .order_by(MarketObservation.trading_date.desc())
        ).first()
        latest_tech_date = db.scalars(
            select(TechnicalIndicatorResult.trading_date)
            .where(
                TechnicalIndicatorResult.security_id == security.id,
                TechnicalIndicatorResult.trading_date <= payload.as_of_date,
            )
            .order_by(TechnicalIndicatorResult.trading_date.desc())
        ).first()
        if latest_tech_date is not None:
            technicals = list(
                db.scalars(
                    select(TechnicalIndicatorResult)
                    .where(
                        TechnicalIndicatorResult.security_id == security.id,
                        TechnicalIndicatorResult.trading_date == latest_tech_date,
                    )
                    .order_by(TechnicalIndicatorResult.indicator_id.asc())
                ).all()
            )

    # 3. Valuations (security-scoped, period-aligned, and publication-time gated)
    valuations: dict[str, ValuationRun] = {}
    val_unknown_pub = False
    val_future_pub = False
    val_period_mismatch = False
    val_null_period = False
    if security is not None:
        for v in db.scalars(
            select(ValuationRun)
            .where(
                ValuationRun.company_id == company_id,
                ValuationRun.security_id == security.id,
                ValuationRun.valuation_date <= payload.as_of_date,
            )
            .order_by(ValuationRun.valuation_date.desc(), ValuationRun.calculated_at.desc())
        ).all():
            if v.financial_period_id is None:
                val_null_period = True
                continue
            if period is None or v.financial_period_id != period.id:
                val_period_mismatch = True
                continue
            if v.published_at is None:
                val_unknown_pub = True
                continue
            if v.published_at.date() > payload.as_of_date:
                val_future_pub = True
                continue
            valuations.setdefault(v.method_id, v)
    if val_null_period:
        limitations.append(
            "Excluded valuation run(s) with NULL financial_period_id (period alignment unverified)."
        )
    if val_period_mismatch:
        limitations.append(
            "Excluded valuation run(s) linked to a different financial_period_id than the "
            "resolved report period."
        )
    if val_unknown_pub:
        limitations.append(
            "Excluded valuation run(s) with unknown published_at from verified historical "
            "selection."
        )
    if val_future_pub:
        limitations.append("Excluded valuation run(s) whose published_at is after as_of_date.")

    # 4. Risks (security-compatible and creation/assessment-time gated)
    risk_candidates = list(
        db.scalars(
            select(RiskAssessmentRun)
            .options(joinedload(RiskAssessmentRun.entries))
            .where(
                RiskAssessmentRun.company_id == company_id,
                RiskAssessmentRun.assessment_date <= payload.as_of_date,
            )
            .order_by(
                RiskAssessmentRun.assessment_date.desc(), RiskAssessmentRun.assessed_at.desc()
            )
        )
        .unique()
        .all()
    )
    risk_future_excluded = False
    risk_security_excluded = False
    eligible_risks: list[RiskAssessmentRun] = []
    for r in risk_candidates:
        if r.assessed_at.date() > payload.as_of_date or r.created_at.date() > payload.as_of_date:
            risk_future_excluded = True
            continue
        if security is not None:
            if r.security_id is not None and r.security_id != security.id:
                risk_security_excluded = True
                continue
        elif r.security_id is not None:
            risk_security_excluded = True
            continue
        eligible_risks.append(r)

    if risk_future_excluded:
        limitations.append("Excluded risk assessment run(s) assessed or created after as_of_date.")
    if risk_security_excluded:
        limitations.append(
            "Excluded risk assessment run(s) belonging to a different or incompatible security."
        )

    risk_run: RiskAssessmentRun | None = None
    if eligible_risks:
        eligible_risks.sort(
            key=lambda r: (
                0 if (security is not None and r.security_id == security.id) else 1,
                -r.assessment_date.toordinal(),
                -r.assessed_at.timestamp(),
                -r.created_at.timestamp(),
            )
        )
        risk_run = eligible_risks[0]
        if security is not None and risk_run.security_id is None:
            limitations.append(
                "Selected company-wide risk assessment run (security_id=None) because no "
                "matching security-specific run was eligible."
            )

    # 5. Frameworks (company-level and creation/evaluation-time gated)
    fw_candidates = list(
        db.scalars(
            select(FrameworkAssessmentRun)
            .options(joinedload(FrameworkAssessmentRun.results))
            .where(
                FrameworkAssessmentRun.company_id == company_id,
                FrameworkAssessmentRun.assessment_date <= payload.as_of_date,
            )
            .order_by(
                FrameworkAssessmentRun.assessment_date.desc(),
                FrameworkAssessmentRun.evaluated_at.desc(),
                FrameworkAssessmentRun.created_at.desc(),
            )
        )
        .unique()
        .all()
    )
    fw_future_excluded = False
    framework_run: FrameworkAssessmentRun | None = None
    for f in fw_candidates:
        if f.evaluated_at.date() > payload.as_of_date or f.created_at.date() > payload.as_of_date:
            fw_future_excluded = True
            continue
        framework_run = f
        break
    if fw_future_excluded:
        limitations.append(
            "Excluded framework assessment run(s) evaluated or created after as_of_date."
        )

    # Build 8 deterministic sections
    sections_spec: list[dict[str, Any]] = []
    global_missing: list[str] = []

    # Section 1: Cover
    cover_claims = [
        _claim(
            claim_type="reported_fact",
            label="company_identity",
            statement=f"{company.legal_name} ({company.sector or 'Unclassified sector'})",
            value=company.legal_name,
            period_or_date=payload.as_of_date.isoformat(),
            source_ref={"company_id": str(company.id), "cin": company.cin},
        ),
        _claim(
            claim_type="calculated_result",
            label="sector_template",
            statement=f"Resolved sector template {defn.template_id} (rev {defn.revision}).",
            value=defn.template_id,
            period_or_date=payload.as_of_date.isoformat(),
            source_ref={"template_assignment_id": str(assignment_id) if assignment_id else None},
        ),
    ]
    if security is not None:
        cover_claims.append(
            _claim(
                claim_type="reported_fact",
                label="security_listing",
                statement=f"{security.exchange}:{security.symbol} (ISIN {security.isin})",
                value=security.symbol,
                period_or_date=payload.as_of_date.isoformat(),
                source_ref={"security_id": str(security.id), "isin": security.isin},
            )
        )
    cover_struct: dict[str, Any] = {
        "company_name": company.legal_name,
        "sector": company.sector,
        "template_id": defn.template_id,
        "template_revision": defn.revision,
        "as_of_date": payload.as_of_date.isoformat(),
        "reporting_basis": selected_basis,
        "security": (
            {"exchange": security.exchange, "symbol": security.symbol, "isin": security.isin}
            if security is not None
            else None
        ),
        "disclaimer": DISCLAIMER_TEXT,
    }
    _append_analyst_note(cover_claims, cover_struct, payload.analyst_notes, "cover")
    cover_missing = [] if security is not None else ["security_id"]
    sections_spec.append(
        {
            "section_key": "cover",
            "section_title": "Cover & Scope",
            "section_order": 1,
            "coverage_status": "complete" if security is not None else "partial",
            "summary_text": (
                f"Structured non-AI research report for {company.legal_name} as of "
                f"{payload.as_of_date.isoformat()} using template '{defn.template_id}'."
            ),
            "structured_content_json": cover_struct,
            "claims_json": cover_claims,
            "missing_data_json": cover_missing,
            "limitations_json": [],
        }
    )

    # Section 3 first (financial_analysis) to feed executive summary coverage accurately
    fin_missing: list[str] = []
    fin_claims: list[dict[str, Any]] = []
    fin_facts: list[dict[str, Any]] = []
    fin_calcs: list[dict[str, Any]] = []
    fin_cov = "missing"
    if period is None:
        fin_missing.append("financial_period")
        fin_summary = "No eligible financial period is available on or before as_of_date."
    else:
        for item in sorted(period.line_items, key=lambda x: (x.statement_type, x.metric_key)):
            val_str = str(item.reported_value) if item.reported_value is not None else None
            ref = {
                "financial_period_id": str(period.id),
                "data_source_id": str(period.data_source_id),
                "retrieval_id": str(period.retrieval_id),
                "normalized_record_id": str(period.normalized_record_id),
            }
            fin_facts.append(
                {
                    "statement_type": item.statement_type,
                    "metric_key": item.metric_key,
                    "value": val_str,
                    "unit": item.unit,
                    "period_end": period.period_end.isoformat(),
                    "source_ref": ref,
                }
            )
            fin_claims.append(
                _claim(
                    claim_type="reported_fact",
                    label=f"{item.statement_type}.{item.metric_key}",
                    statement=f"Reported {item.metric_key}={val_str} {item.unit}.",
                    value=val_str,
                    unit=item.unit,
                    period_or_date=period.period_end.isoformat(),
                    source_ref=ref,
                )
            )
        for r in ratios:
            val_str = str(r.ratio_value) if r.ratio_value is not None else None
            ref = {
                "ratio_result_id": str(r.id),
                "financial_period_id": str(period.id),
                "formula_version": r.catalogue_version,
            }
            fin_calcs.append(
                {
                    "kind": "ratio",
                    "id": r.ratio_id,
                    "status": r.status,
                    "value": val_str,
                    "unit": r.unit,
                    "period_end": period.period_end.isoformat(),
                    "source_ref": ref,
                }
            )
            fin_claims.append(
                _claim(
                    claim_type="calculated_result",
                    label=f"ratio.{r.ratio_id}",
                    statement=f"T11 {r.ratio_id}={val_str} ({r.status}).",
                    value=val_str,
                    unit=r.unit,
                    period_or_date=period.period_end.isoformat(),
                    source_ref=ref,
                )
            )
        for g in growths:
            val_str = str(g.growth_pct) if g.growth_pct is not None else None
            ref = {
                "growth_result_id": str(g.id),
                "financial_period_id": str(period.id),
                "formula_version": g.catalogue_version,
            }
            fin_calcs.append(
                {
                    "kind": "growth",
                    "id": g.metric_id,
                    "growth_type": g.growth_type,
                    "status": g.status,
                    "value": val_str,
                    "unit": g.unit,
                    "period_end": period.period_end.isoformat(),
                    "source_ref": ref,
                }
            )
            fin_claims.append(
                _claim(
                    claim_type="calculated_result",
                    label=f"growth.{g.metric_id}",
                    statement=f"T12 {g.metric_id} ({g.growth_type})={val_str}% ({g.status}).",
                    value=val_str,
                    unit=g.unit,
                    period_or_date=period.period_end.isoformat(),
                    source_ref=ref,
                )
            )
        if not ratios:
            fin_missing.append("ratios")
        if not growths:
            fin_missing.append("growth_results")
        if t10_summary.get("evaluated_count", 0) == 0:
            fin_missing.append("t10_validation_results")
            fin_cov = "partial"
        elif t10_summary.get("failed_error_rules"):
            fin_cov = "blocked_by_quality"
        elif fin_missing:
            fin_cov = "partial"
        else:
            fin_cov = "complete"
        failed_errs = t10_summary.get("failed_error_rules")
        fin_summary = (
            f"Financial period ending {period.period_end.isoformat()} ({period.reporting_basis}, "
            f"{period.currency}): {len(fin_facts)} reported line items, {len(ratios)} ratios, "
            f"{len(growths)} growth metrics; T10 failed_errors={failed_errs}."
        )
        fin_claims.append(
            _claim(
                claim_type="interpretation",
                label="financial_analysis.summary",
                statement=fin_summary,
                period_or_date=period.period_end.isoformat(),
                source_ref={"financial_period_id": str(period.id)},
            )
        )
    fin_struct: dict[str, Any] = {
        "period_end": period.period_end.isoformat() if period else None,
        "reporting_basis": period.reporting_basis if period else selected_basis,
        "currency": period.currency if period else None,
        "t10_quality": t10_summary,
        "reported_facts": fin_facts,
        "calculated_results": fin_calcs,
    }
    _append_analyst_note(fin_claims, fin_struct, payload.analyst_notes, "financial_analysis")
    global_missing.extend(fin_missing)

    # Section 4: Technical Analysis
    tech_missing: list[str] = []
    tech_claims: list[dict[str, Any]] = []
    tech_calcs: list[dict[str, Any]] = []
    latest_price_fact: dict[str, Any] | None = None
    if security is None:
        tech_missing.append("security_id")
    if security is not None and latest_obs is None:
        tech_missing.append("market_observation")
    if security is not None and not technicals:
        tech_missing.append("technical_indicators")

    if latest_obs is not None:
        p_ref = {
            "market_observation_id": str(latest_obs.id),
            "security_id": str(latest_obs.security_id),
            "data_source_id": str(latest_obs.data_source_id),
            "retrieval_id": str(latest_obs.retrieval_id),
            "normalized_record_id": str(latest_obs.normalized_record_id),
        }
        latest_price_fact = {
            "trading_date": latest_obs.trading_date.isoformat(),
            "close": str(latest_obs.close),
            "unit": latest_obs.price_unit,
            "adjustment_policy": latest_obs.adjustment_policy,
            "source_ref": p_ref,
        }
        tech_claims.append(
            _claim(
                claim_type="reported_fact",
                label="market.latest_close",
                statement=(
                    f"Latest unadjusted EOD close on {latest_obs.trading_date.isoformat()} "
                    f"is {latest_obs.close} {latest_obs.price_unit}."
                ),
                value=str(latest_obs.close),
                unit=latest_obs.price_unit,
                period_or_date=latest_obs.trading_date.isoformat(),
                source_ref=p_ref,
            )
        )
    for ti in technicals:
        val_str = str(ti.value) if ti.value is not None else None
        t_ref = {
            "technical_indicator_result_id": str(ti.id),
            "catalogue_version": ti.catalogue_version,
            "adjustment_policy": ti.adjustment_policy,
            "data_source_id": str(ti.data_source_id),
        }
        tech_calcs.append(
            {
                "indicator_id": ti.indicator_id,
                "parameter_key": ti.parameter_key,
                "status": ti.status,
                "value": val_str,
                "components": ti.components_json,
                "unit": ti.unit,
                "trading_date": ti.trading_date.isoformat(),
                "source_ref": t_ref,
            }
        )
        tech_claims.append(
            _claim(
                claim_type="calculated_result",
                label=f"technical.{ti.indicator_id}.{ti.parameter_key}",
                statement=f"T13 {ti.indicator_id} ({ti.parameter_key})={val_str} ({ti.status}).",
                value=val_str,
                unit=ti.unit,
                period_or_date=ti.trading_date.isoformat(),
                source_ref=t_ref,
            )
        )
    tech_cov = (
        "complete"
        if (latest_obs is not None and technicals)
        else ("partial" if (latest_obs is not None or technicals) else "missing")
    )
    tech_summary = (
        f"Market close={latest_obs.close if latest_obs else 'unavailable'}; "
        f"{len(technicals)} technical indicator(s) persisted on or before "
        f"{payload.as_of_date.isoformat()}."
    )
    tech_claims.append(
        _claim(
            claim_type="interpretation",
            label="technical_analysis.summary",
            statement=tech_summary,
            period_or_date=payload.as_of_date.isoformat(),
        )
    )
    tech_struct: dict[str, Any] = {
        "latest_market_observation": latest_price_fact,
        "indicators": tech_calcs,
    }
    _append_analyst_note(tech_claims, tech_struct, payload.analyst_notes, "technical_analysis")
    global_missing.extend(tech_missing)

    # Section 5: Valuation
    val_missing: list[str] = []
    val_claims: list[dict[str, Any]] = []
    val_items: list[dict[str, Any]] = []
    if security is None:
        val_missing.append("security_id")
    else:
        if not valuations:
            val_missing.append("valuation_runs")
        if val_null_period:
            val_missing.append("valuation_financial_period_missing")
        if val_period_mismatch:
            val_missing.append("valuation_financial_period_mismatch")
        if val_unknown_pub:
            val_missing.append("valuation_published_at_unknown")
        if val_future_pub:
            val_missing.append("valuation_published_after_as_of_date")

    for method_id, vrun in sorted(valuations.items()):
        v_ref = {
            "valuation_run_id": str(vrun.id),
            "formula_version": vrun.formula_version,
            "valuation_date": vrun.valuation_date.isoformat(),
            "security_id": str(vrun.security_id) if vrun.security_id else None,
        }
        val_items.append(
            {
                "method_id": method_id,
                "suitability_tier": vrun.suitability_tier,
                "status": vrun.status,
                "intrinsic_value_per_share": (
                    str(vrun.intrinsic_value_per_share)
                    if vrun.intrinsic_value_per_share is not None
                    else None
                ),
                "multiple_value": (
                    str(vrun.multiple_value) if vrun.multiple_value is not None else None
                ),
                "currency": vrun.currency,
                "assumptions": vrun.assumptions_json,
                "source_ref": v_ref,
            }
        )
        val_claims.append(
            _claim(
                claim_type="calculated_result",
                label=f"valuation.{method_id}",
                statement=(
                    f"T15 {method_id} ({vrun.suitability_tier}, {vrun.status}): "
                    f"intrinsic={vrun.intrinsic_value_per_share}, multiple={vrun.multiple_value}."
                ),
                value=(
                    str(vrun.intrinsic_value_per_share)
                    if vrun.intrinsic_value_per_share is not None
                    else (str(vrun.multiple_value) if vrun.multiple_value is not None else None)
                ),
                unit=vrun.currency if vrun.intrinsic_value_per_share is not None else "multiple",
                period_or_date=vrun.valuation_date.isoformat(),
                source_ref=v_ref,
            )
        )
        if vrun.assumptions_json:
            val_claims.append(
                _claim(
                    claim_type="analyst_assumption",
                    label=f"valuation.{method_id}.assumptions",
                    statement=f"Explicit analyst assumptions for {method_id}.",
                    value=vrun.assumptions_json,
                    period_or_date=vrun.valuation_date.isoformat(),
                    source_ref={"valuation_run_id": str(vrun.id)},
                )
            )
    val_cov = "complete" if valuations else "missing"
    val_summary = (
        f"Persisted T15 valuation methods: {sorted(valuations.keys())}."
        if valuations
        else "No eligible T15 valuation runs available."
    )
    val_claims.append(
        _claim(
            claim_type="interpretation",
            label="valuation.summary",
            statement=val_summary,
            period_or_date=payload.as_of_date.isoformat(),
        )
    )
    val_struct: dict[str, Any] = {"template_id": defn.template_id, "valuations": val_items}
    _append_analyst_note(val_claims, val_struct, payload.analyst_notes, "valuation")
    global_missing.extend(val_missing)

    # Section 6: Investor Frameworks (T17)
    fw_missing: list[str] = []
    fw_claims: list[dict[str, Any]] = []
    fw_items: list[dict[str, Any]] = []
    if framework_run is None:
        fw_missing.append("framework_assessment_run")
        fw_cov = "missing"
        fw_summary = "No eligible T17 investor-principle assessment run available."
    else:
        for res in sorted(framework_run.results, key=lambda r: (r.framework_id, r.criterion_id)):
            f_ref = {
                "framework_assessment_run_id": str(framework_run.id),
                "catalogue_version": framework_run.catalogue_version,
                "catalogue_revision": res.catalogue_revision,
            }
            fw_items.append(
                {
                    "framework_id": res.framework_id,
                    "criterion_id": res.criterion_id,
                    "status": res.status,
                    "explanation": res.explanation,
                    "metric_values": res.metric_values_json,
                    "unit": res.unit,
                    "period_end": res.period_end.isoformat() if res.period_end else None,
                    "source_ref": f_ref,
                }
            )
            fw_claims.append(
                _claim(
                    claim_type="calculated_result",
                    label=f"framework.{res.framework_id}.{res.criterion_id}",
                    statement=f"{res.criterion_id}={res.status}: {res.explanation}",
                    value=res.status,
                    unit=res.unit,
                    period_or_date=res.period_end.isoformat() if res.period_end else None,
                    source_ref=f_ref,
                )
            )
        fw_cov = "complete"
        fw_summary = (
            f"T17 checklist assessment ({framework_run.catalogue_version}): "
            f"{framework_run.summary_json.get('by_status', {})}."
        )
        fw_claims.append(
            _claim(
                claim_type="interpretation",
                label="investor_frameworks.summary",
                statement=fw_summary,
                period_or_date=framework_run.assessment_date.isoformat(),
                source_ref={"framework_assessment_run_id": str(framework_run.id)},
            )
        )
    fw_struct: dict[str, Any] = {
        "framework_assessment_run_id": str(framework_run.id) if framework_run else None,
        "summary": framework_run.summary_json if framework_run else {},
        "not_applicable_criteria": (
            framework_run.not_applicable_criteria_json if framework_run else []
        ),
        "results": fw_items,
    }
    _append_analyst_note(fw_claims, fw_struct, payload.analyst_notes, "investor_frameworks")
    global_missing.extend(fw_missing)

    # Section 7: Risk Register (T16)
    rk_missing: list[str] = []
    rk_claims: list[dict[str, Any]] = []
    rk_items: list[dict[str, Any]] = []
    if risk_run is None:
        rk_missing.append("risk_assessment_run")
        rk_cov = "missing"
        rk_summary = "No eligible T16 risk assessment run available."
    else:
        for ent in sorted(risk_run.entries, key=lambda e: e.rule_id):
            r_ref = {
                "risk_assessment_run_id": str(risk_run.id),
                "rule_set_id": risk_run.rule_set_id,
            }
            rk_items.append(
                {
                    "rule_id": ent.rule_id,
                    "risk_category": ent.category,
                    "assessment_status": ent.assessment_status,
                    "likelihood": ent.likelihood,
                    "impact": ent.impact,
                    "evidence": ent.evidence_json,
                    "missing_evidence": ent.missing_evidence_json,
                    "source_ref": r_ref,
                }
            )
            rk_claims.append(
                _claim(
                    claim_type="calculated_result",
                    label=f"risk.{ent.rule_id}",
                    statement=(
                        f"T16 {ent.rule_id} ({ent.assessment_status}): "
                        f"likelihood={ent.likelihood}, impact={ent.impact}."
                    ),
                    value={"likelihood": ent.likelihood, "impact": ent.impact},
                    period_or_date=risk_run.assessment_date.isoformat(),
                    source_ref=r_ref,
                )
            )
        rk_cov = "complete"
        rk_summary = (
            f"T16 risk register ({risk_run.rule_set_id}): {len(rk_items)} rules evaluated; "
            f"{len(risk_run.stress_results_json or [])} stress scenario(s)."
        )
        rk_claims.append(
            _claim(
                claim_type="interpretation",
                label="risk_register.summary",
                statement=rk_summary,
                period_or_date=risk_run.assessment_date.isoformat(),
                source_ref={"risk_assessment_run_id": str(risk_run.id)},
            )
        )
    rk_struct: dict[str, Any] = {
        "risk_assessment_run_id": str(risk_run.id) if risk_run else None,
        "entries": rk_items,
        "stress_results": risk_run.stress_results_json if risk_run else [],
    }
    _append_analyst_note(rk_claims, rk_struct, payload.analyst_notes, "risk_register")
    global_missing.extend(rk_missing)

    # Deduplicate missing items preserving order
    unique_missing = list(dict.fromkeys(cover_missing + global_missing))
    data_coverage = {
        "financial_analysis": fin_cov,
        "technical_analysis": tech_cov,
        "valuation": val_cov,
        "investor_frameworks": fw_cov,
        "risk_register": rk_cov,
        "t10_failed_error_rules": t10_summary.get("failed_error_rules", []),
        "t10_warning_rules": t10_summary.get("warning_rules", []),
    }

    # Section 2: Executive Summary
    exec_summary_text = (
        f"{company.legal_name} ({defn.template_id}) as of {payload.as_of_date.isoformat()}: "
        f"financial={fin_cov}, technical={tech_cov}, valuation={val_cov}, "
        f"frameworks={fw_cov}, risks={rk_cov}. Missing inputs: {unique_missing or 'none'}."
    )
    exec_claims = [
        _claim(
            claim_type="interpretation",
            label="executive_summary.overview",
            statement=exec_summary_text,
            period_or_date=payload.as_of_date.isoformat(),
            source_ref={"template_id": defn.template_id},
        )
    ]
    exec_struct: dict[str, Any] = {
        "coverage": data_coverage,
        "missing_data": unique_missing,
        "highlights": {
            "financial_summary": fin_summary,
            "valuation_summary": val_summary,
            "risk_summary": rk_summary,
            "framework_summary": fw_summary,
        },
    }
    _append_analyst_note(exec_claims, exec_struct, payload.analyst_notes, "executive_summary")
    sections_spec.append(
        {
            "section_key": "executive_summary",
            "section_title": "Executive Summary",
            "section_order": 2,
            "coverage_status": "complete" if not unique_missing else "partial",
            "summary_text": exec_summary_text,
            "structured_content_json": exec_struct,
            "claims_json": exec_claims,
            "missing_data_json": unique_missing,
            "limitations_json": limitations,
        }
    )
    sections_spec.extend(
        [
            {
                "section_key": "financial_analysis",
                "section_title": "Financial Analysis & Quality",
                "section_order": 3,
                "coverage_status": fin_cov,
                "summary_text": fin_summary,
                "structured_content_json": fin_struct,
                "claims_json": fin_claims,
                "missing_data_json": fin_missing,
                "limitations_json": [],
            },
            {
                "section_key": "technical_analysis",
                "section_title": "Market & Technical Analysis",
                "section_order": 4,
                "coverage_status": tech_cov,
                "summary_text": tech_summary,
                "structured_content_json": tech_struct,
                "claims_json": tech_claims,
                "missing_data_json": tech_missing,
                "limitations_json": [],
            },
            {
                "section_key": "valuation",
                "section_title": "Valuation & Assumptions",
                "section_order": 5,
                "coverage_status": val_cov,
                "summary_text": val_summary,
                "structured_content_json": val_struct,
                "claims_json": val_claims,
                "missing_data_json": val_missing,
                "limitations_json": [],
            },
            {
                "section_key": "investor_frameworks",
                "section_title": "Investor-Principle Checklists",
                "section_order": 6,
                "coverage_status": fw_cov,
                "summary_text": fw_summary,
                "structured_content_json": fw_struct,
                "claims_json": fw_claims,
                "missing_data_json": fw_missing,
                "limitations_json": [],
            },
            {
                "section_key": "risk_register",
                "section_title": "Risk Register & Stress Tests",
                "section_order": 7,
                "coverage_status": rk_cov,
                "summary_text": rk_summary,
                "structured_content_json": rk_struct,
                "claims_json": rk_claims,
                "missing_data_json": rk_missing,
                "limitations_json": [],
            },
        ]
    )

    # Section 8: Limitations & Methodology
    methodology = {
        "report_catalogue_version": REPORT_CATALOGUE_VERSION,
        "report_catalogue_revision": REPORT_CATALOGUE_REVISION,
        "template_id": defn.template_id,
        "template_revision": defn.revision,
        "quality_rule_set_id": quality_rules.RULE_SET_ID,
        "valuation_methods": {k: v.formula_version for k, v in sorted(valuations.items())},
        "risk_rule_set_id": risk_run.rule_set_id if risk_run else None,
        "framework_catalogue_version": framework_run.catalogue_version if framework_run else None,
    }
    lim_claims = [
        _claim(
            claim_type="interpretation",
            label="limitations_and_methodology.summary",
            statement=(
                f"Methodology {REPORT_CATALOGUE_VERSION} ({REPORT_CATALOGUE_REVISION}); "
                f"missing={unique_missing or 'none'}."
            ),
            period_or_date=payload.as_of_date.isoformat(),
            source_ref=methodology,
        )
    ]
    lim_struct: dict[str, Any] = {
        "methodology": methodology,
        "missing_data": unique_missing,
        "limitations": limitations,
        "disclaimer": DISCLAIMER_TEXT,
    }
    _append_analyst_note(
        lim_claims, lim_struct, payload.analyst_notes, "limitations_and_methodology"
    )
    sections_spec.append(
        {
            "section_key": "limitations_and_methodology",
            "section_title": "Limitations, Missing Data & Methodology",
            "section_order": 8,
            "coverage_status": "complete",
            "summary_text": (
                f"Recorded {len(limitations)} limitation(s) and {len(unique_missing)} "
                "missing data item(s)."
            ),
            "structured_content_json": lim_struct,
            "claims_json": lim_claims,
            "missing_data_json": unique_missing,
            "limitations_json": limitations,
        }
    )

    input_snapshot = {
        "company_id": str(company_id),
        "security_id": str(security.id) if security else None,
        "financial_period_id": str(period.id) if period else None,
        "annual_period_ids": [str(p.id) for p in annuals],
        "latest_market_observation_id": str(latest_obs.id) if latest_obs else None,
        "technical_indicator_ids": [str(t.id) for t in technicals],
        "valuation_run_ids": {k: str(v.id) for k, v in sorted(valuations.items())},
        "valuation_runs": {
            k: {
                "id": str(v.id),
                "valuation_date": v.valuation_date.isoformat(),
                "published_at": v.published_at.isoformat() if v.published_at else None,
                "calculated_at": v.calculated_at.isoformat(),
                "security_id": str(v.security_id) if v.security_id else None,
                "financial_period_id": str(v.financial_period_id)
                if v.financial_period_id
                else None,
            }
            for k, v in sorted(valuations.items())
        },
        "risk_assessment_run_id": str(risk_run.id) if risk_run else None,
        "risk_assessment_run": (
            {
                "id": str(risk_run.id),
                "assessment_date": risk_run.assessment_date.isoformat(),
                "assessed_at": risk_run.assessed_at.isoformat(),
                "created_at": risk_run.created_at.isoformat(),
                "security_id": str(risk_run.security_id) if risk_run.security_id else None,
            }
            if risk_run
            else None
        ),
        "framework_assessment_run_id": str(framework_run.id) if framework_run else None,
        "framework_assessment_run": (
            {
                "id": str(framework_run.id),
                "assessment_date": framework_run.assessment_date.isoformat(),
                "evaluated_at": framework_run.evaluated_at.isoformat(),
                "created_at": framework_run.created_at.isoformat(),
            }
            if framework_run
            else None
        ),
    }
    repro_manifest = build_reproducibility_manifest(
        company_id=company_id,
        payload=payload,
        security=security,
        period=period,
        annuals=annuals,
        selected_basis=selected_basis,
        defn=defn,
        assignment=resolution.assignment,
        ratios=ratios,
        growths=growths,
        latest_obs=latest_obs,
        technicals=technicals,
        valuations=valuations,
        risk_run=risk_run,
        framework_run=framework_run,
    )
    repro_hash = compute_reproducibility_hash(repro_manifest)

    canonical_payload = {
        "input_snapshot": input_snapshot,
        "data_coverage": data_coverage,
        "missing_data": unique_missing,
        "limitations": limitations,
        "methodology": methodology,
        "sections": sections_spec,
    }
    checksum = hashlib.sha256(canonical_json(canonical_payload).encode("utf-8")).hexdigest()

    now = datetime.now(UTC)
    run = ResearchReportRun(
        company_id=company_id,
        security_id=security.id if security else None,
        financial_period_id=period.id if period else None,
        template_assignment_id=assignment_id,
        template_id=defn.template_id,
        template_revision=defn.revision,
        as_of_date=payload.as_of_date,
        reporting_basis=selected_basis,
        report_catalogue_version=REPORT_CATALOGUE_VERSION,
        report_catalogue_revision=REPORT_CATALOGUE_REVISION,
        input_snapshot_json=input_snapshot,
        data_coverage_json=data_coverage,
        missing_data_json=unique_missing,
        limitations_json=limitations,
        methodology_json=methodology,
        disclaimer=DISCLAIMER_TEXT,
        content_checksum=checksum,
        parent_run_id=payload.parent_run_id,
        scenario_label=payload.scenario_label.strip() if payload.scenario_label else None,
        reproducibility_hash=repro_hash,
        reproducibility_manifest_json=repro_manifest,
        created_by=payload.created_by,
        generated_at=now,
    )
    for sec_data in sections_spec:
        run.sections.append(ResearchReportSection(**sec_data, generated_at=now))

    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def get_latest_research_report(db: Session, company_id: UUID) -> ResearchReportRun:
    """Return the latest persisted research report for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")
    run = db.scalars(
        select(ResearchReportRun)
        .options(joinedload(ResearchReportRun.sections))
        .where(ResearchReportRun.company_id == company_id)
        .order_by(ResearchReportRun.as_of_date.desc(), ResearchReportRun.generated_at.desc())
    ).first()
    if run is None:
        raise NotFoundError(f"No research report found for company {company_id}.")
    return run


def list_research_reports(db: Session, company_id: UUID) -> list[ResearchReportRun]:
    """List append-only research report history for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"Company {company_id} not found.")
    return list(
        db.scalars(
            select(ResearchReportRun)
            .where(ResearchReportRun.company_id == company_id)
            .order_by(ResearchReportRun.as_of_date.desc(), ResearchReportRun.generated_at.desc())
        ).all()
    )


def get_research_report_by_id(db: Session, report_id: UUID) -> ResearchReportRun:
    """Return a single persisted research report with its ordered sections."""
    run = db.scalars(
        select(ResearchReportRun)
        .options(joinedload(ResearchReportRun.sections))
        .where(ResearchReportRun.id == report_id)
    ).first()
    if run is None:
        raise NotFoundError(f"Research report {report_id} not found.")
    return run


def verify_research_report(
    db: Session,
    report_id: UUID,
    compare_to_id: UUID | None = None,
) -> dict[str, Any]:
    """Verify reproducibility manifest integrity and optionally compare two persisted runs."""
    baseline = get_research_report_by_id(db, report_id)
    candidate = get_research_report_by_id(db, compare_to_id) if compare_to_id else None
    return verify_report_reproducibility(baseline, candidate)
