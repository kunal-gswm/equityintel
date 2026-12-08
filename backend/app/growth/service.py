"""Deterministic financial growth and trend analytics service."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.growth.catalogue import (
    CATALOGUE_VERSION,
    GROWTH_CATALOGUE,
    GROWTH_TYPES_BY_FREQUENCY,
    GrowthMetricDefinition,
)
from app.growth.models import GrowthResult
from app.growth.schemas import GrowthHistoryEntry, GrowthResultRead
from app.quality import service as quality_service
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.securities.models import Company
from app.securities.service import NotFoundError, ValidationDomainError

_PCT_QUANT = Decimal("0.0001")
_HUNDRED = Decimal("100")
_SMALL_BASE_PCT = Decimal("500")
_MAX_DURATION_DIFF_DAYS = 15


def _load_validations(db: Session, period_id: UUID) -> list[ValidationResult]:
    vals = list(
        db.scalars(
            select(ValidationResult).where(ValidationResult.financial_period_id == period_id)
        ).all()
    )
    if not vals:
        vals = quality_service.validate_financial_period(db, period_id)
    return vals


def _extract_metric_value(
    db: Session,
    period: FinancialPeriod,
    defn: GrowthMetricDefinition,
) -> tuple[Decimal | None, str | None, dict[str, Any], str | None]:
    """Return (value, unit, meta, missing_reason) for a metric in one period."""
    items = {(i.statement_type, i.metric_key): i for i in period.line_items}

    if defn.metric_id == "eps_growth":
        eps_ratio = db.scalars(
            select(RatioResult)
            .where(
                RatioResult.financial_period_id == period.id,
                RatioResult.ratio_id == "eps",
                RatioResult.status == "calculated",
            )
            .limit(1)
        ).first()
        if eps_ratio is not None and eps_ratio.ratio_value is not None:
            return (
                eps_ratio.ratio_value,
                "per_share",
                {"source": "ratio_results.eps", "ratio_result_id": str(eps_ratio.id)},
                None,
            )
        eps_item = items.get(("income_statement", "eps"))
        if eps_item is not None and eps_item.reported_value is not None:
            return (
                eps_item.reported_value,
                eps_item.unit,
                {"source": "income_statement.eps"},
                None,
            )
        return None, None, {}, "missing calculated T11 eps or income_statement.eps"

    if defn.metric_id == "free_cash_flow_growth":
        cfo = items.get(("cash_flow", "operating_cash_flow"))
        capex = items.get(("cash_flow", "capital_expenditure"))
        if cfo is None or cfo.reported_value is None:
            return None, None, {}, "missing cash_flow.operating_cash_flow"
        if capex is None or capex.reported_value is None:
            return None, None, {}, "missing cash_flow.capital_expenditure"
        if cfo.unit != capex.unit:
            return (
                None,
                None,
                {},
                f"incompatible units between CFO ({cfo.unit}) and capex ({capex.unit})",
            )
        fcf = cfo.reported_value - abs(capex.reported_value)
        return (
            fcf,
            cfo.unit,
            {
                "cfo": str(cfo.reported_value),
                "capex_raw": str(capex.reported_value),
                "capex_sign_convention": "outflow_magnitude_subtracted",
                "fcf": str(fcf),
            },
            None,
        )

    stmt_type, metric_key = defn.required_metrics[0]
    item: FinancialLineItem | None = items.get((stmt_type, metric_key))
    if item is None or item.reported_value is None:
        return None, None, {}, f"missing {stmt_type}.{metric_key}"
    return item.reported_value, item.unit, {"metric": f"{stmt_type}.{metric_key}"}, None


def _find_comparison_period(
    current: FinancialPeriod,
    candidates: list[FinancialPeriod],
    min_days: int,
    max_days: int,
) -> tuple[FinancialPeriod | None, str | None]:
    curr_dur = (current.period_end - current.period_start).days + 1
    in_window: list[tuple[int, FinancialPeriod]] = []
    for cand in candidates:
        if cand.id == current.id:
            continue
        if (
            cand.reporting_basis != current.reporting_basis
            or cand.reporting_frequency != current.reporting_frequency
            or cand.currency != current.currency
        ):
            continue
        diff_days = (current.period_end - cand.period_end).days
        if min_days <= diff_days <= max_days:
            in_window.append((diff_days, cand))

    if not in_window:
        return None, f"no comparison period found within {min_days}-{max_days} days prior"

    in_window.sort(key=lambda pair: pair[0])
    chosen = in_window[0][1]
    chosen_dur = (chosen.period_end - chosen.period_start).days + 1
    if abs(curr_dur - chosen_dur) > _MAX_DURATION_DIFF_DAYS:
        return (
            None,
            f"incompatible period durations ({curr_dur}d vs {chosen_dur}d)",
        )
    return chosen, None


def calculate_growth_for_period(
    db: Session,
    period_id: UUID,
) -> list[GrowthResult]:
    """Calculate deterministic growth metrics for one financial period."""
    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.id == period_id)
    )
    current = db.scalars(stmt).unique().one_or_none()
    if current is None:
        raise NotFoundError(f"financial period {period_id} not found")

    growth_specs = GROWTH_TYPES_BY_FREQUENCY[current.reporting_frequency]
    all_company_periods = list(
        db.scalars(
            select(FinancialPeriod)
            .options(joinedload(FinancialPeriod.line_items))
            .where(
                FinancialPeriod.company_id == current.company_id,
                FinancialPeriod.period_end < current.period_end,
            )
            .order_by(FinancialPeriod.period_end.desc())
        )
        .unique()
        .all()
    )

    curr_vals = _load_validations(db, current.id)
    validations_by_period: dict[UUID, list[ValidationResult]] = {current.id: curr_vals}

    calculated_at = datetime.now(UTC)
    results: list[GrowthResult] = []

    for growth_type, min_days, max_days in growth_specs:
        comp_period, comp_reason = _find_comparison_period(
            current, all_company_periods, min_days, max_days
        )
        comp_vals: list[ValidationResult] = []
        if comp_period is not None:
            if comp_period.id not in validations_by_period:
                validations_by_period[comp_period.id] = _load_validations(db, comp_period.id)
            comp_vals = validations_by_period[comp_period.id]

        combined_vals = [*curr_vals, *comp_vals]
        blocking_failures = {
            v.rule_id: v
            for v in combined_vals
            if v.status == "failed" and v.severity == "error"
        }
        warnings = [
            {"rule_id": v.rule_id, "period_id": str(v.financial_period_id), "msg": v.explanation}
            for v in combined_vals
            if v.severity == "warning"
        ]
        val_refs = {
            "validation_result_ids": [str(v.id) for v in combined_vals],
            "warnings": warnings,
        }

        for defn in GROWTH_CATALOGUE:
            if comp_period is None:
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=None,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=None,
                        previous_value=None,
                        growth_pct=None,
                        status="insufficient_data",
                        currency=current.currency,
                        unit=None,
                        inputs_json={"reason": comp_reason},
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation=comp_reason,
                        calculated_at=calculated_at,
                    )
                )
                continue

            blocked_by = [r for r in defn.blocking_rules if r in blocking_failures]
            if blocked_by:
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=comp_period.id,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=None,
                        previous_value=None,
                        growth_pct=None,
                        status="blocked_by_quality",
                        currency=current.currency,
                        unit=None,
                        inputs_json={"blocked_by_rules": blocked_by},
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation=f"blocked by T10 quality error(s): {', '.join(blocked_by)}",
                        calculated_at=calculated_at,
                    )
                )
                continue

            curr_val, curr_unit, curr_meta, curr_err = _extract_metric_value(db, current, defn)
            prev_val, prev_unit, prev_meta, prev_err = _extract_metric_value(
                db, comp_period, defn
            )

            if curr_err or curr_val is None or prev_err or prev_val is None:
                reason = curr_err or prev_err or "missing metric input"
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=comp_period.id,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=curr_val,
                        previous_value=prev_val,
                        growth_pct=None,
                        status="insufficient_data",
                        currency=current.currency,
                        unit=curr_unit or prev_unit,
                        inputs_json={"current": curr_meta, "previous": prev_meta},
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation=reason,
                        calculated_at=calculated_at,
                    )
                )
                continue

            if curr_unit != prev_unit:
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=comp_period.id,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=curr_val,
                        previous_value=prev_val,
                        growth_pct=None,
                        status="insufficient_data",
                        currency=current.currency,
                        unit=None,
                        inputs_json={"curr_unit": curr_unit, "prev_unit": prev_unit},
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation=f"incompatible units: {curr_unit} vs {prev_unit}",
                        calculated_at=calculated_at,
                    )
                )
                continue

            inputs_payload = {
                "current": curr_meta,
                "previous": prev_meta,
                "absolute_change": str(curr_val - prev_val),
            }

            if prev_val == Decimal("0"):
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=comp_period.id,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=curr_val,
                        previous_value=prev_val,
                        growth_pct=None,
                        status="not_calculable",
                        currency=current.currency,
                        unit=curr_unit,
                        inputs_json=inputs_payload,
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation="previous value is zero; percentage growth is undefined",
                        calculated_at=calculated_at,
                    )
                )
                continue

            if prev_val < Decimal("0"):
                results.append(
                    GrowthResult(
                        company_id=current.company_id,
                        current_period_id=current.id,
                        comparison_period_id=comp_period.id,
                        metric_id=defn.metric_id,
                        growth_type=growth_type,
                        reporting_basis=current.reporting_basis,
                        current_value=curr_val,
                        previous_value=prev_val,
                        growth_pct=None,
                        status="not_meaningful",
                        currency=current.currency,
                        unit=curr_unit,
                        inputs_json=inputs_payload,
                        validation_refs_json=val_refs,
                        catalogue_version=CATALOGUE_VERSION,
                        explanation=(
                            "negative previous value; percentage growth is not meaningful "
                            "(absolute change recorded)"
                        ),
                        calculated_at=calculated_at,
                    )
                )
                continue

            growth_pct = (
                ((curr_val - prev_val) / abs(prev_val)) * _HUNDRED
            ).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)

            notes: list[str] = []
            if curr_val < Decimal("0"):
                notes.append("sign_change: positive base to negative current value")
            if abs(growth_pct) > _SMALL_BASE_PCT:
                notes.append("extreme growth percentage driven by small comparison base")

            results.append(
                GrowthResult(
                    company_id=current.company_id,
                    current_period_id=current.id,
                    comparison_period_id=comp_period.id,
                    metric_id=defn.metric_id,
                    growth_type=growth_type,
                    reporting_basis=current.reporting_basis,
                    current_value=curr_val,
                    previous_value=prev_val,
                    growth_pct=growth_pct,
                    status="calculated",
                    currency=current.currency,
                    unit=curr_unit,
                    inputs_json=inputs_payload,
                    validation_refs_json=val_refs,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation="; ".join(notes) if notes else None,
                    calculated_at=calculated_at,
                )
            )

    db.execute(
        delete(GrowthResult).where(
            GrowthResult.current_period_id == current.id,
            GrowthResult.catalogue_version == CATALOGUE_VERSION,
        )
    )
    for res in results:
        db.add(res)
    db.commit()
    for res in results:
        db.refresh(res)
    return results


def calculate_growth_for_company(db: Session, company_id: UUID) -> list[GrowthResult]:
    """Calculate growth metrics across all financial periods for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")
    periods = list(
        db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == company_id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    all_results: list[GrowthResult] = []
    for p in periods:
        all_results.extend(calculate_growth_for_period(db, p.id))
    return all_results


def get_period_growth(
    db: Session,
    period_id: UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[GrowthResult]:
    """Retrieve stored growth results for a financial period."""
    if db.get(FinancialPeriod, period_id) is None:
        raise NotFoundError(f"financial period {period_id} not found")
    stmt = (
        select(GrowthResult)
        .where(GrowthResult.current_period_id == period_id)
        .order_by(GrowthResult.growth_type.asc(), GrowthResult.metric_id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt).all())


def query_company_growth_history(
    db: Session,
    company_id: UUID,
    metric_id: str | None = None,
    growth_type: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    reporting_basis: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[GrowthHistoryEntry]:
    """Query a company's growth history by metric, growth type, date range, and basis."""
    if start_date and end_date and end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    stmt = (
        select(GrowthResult, FinancialPeriod)
        .join(FinancialPeriod, GrowthResult.current_period_id == FinancialPeriod.id)
        .where(GrowthResult.company_id == company_id)
        .order_by(
            FinancialPeriod.period_end.asc(),
            GrowthResult.growth_type.asc(),
            GrowthResult.metric_id.asc(),
        )
    )
    if metric_id is not None:
        stmt = stmt.where(GrowthResult.metric_id == metric_id)
    if growth_type is not None:
        stmt = stmt.where(GrowthResult.growth_type == growth_type)
    if start_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end >= start_date)
    if end_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end <= end_date)
    if reporting_basis is not None:
        stmt = stmt.where(GrowthResult.reporting_basis == reporting_basis)

    rows = db.execute(stmt.limit(limit).offset(offset)).all()
    return [
        GrowthHistoryEntry(
            period_start=period.period_start,
            period_end=period.period_end,
            fiscal_year=period.fiscal_year,
            growth=GrowthResultRead.model_validate(growth),
        )
        for growth, period in rows
    ]
