"""Deterministic fundamental-ratio calculation service."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.quality import service as quality_service
from app.quality.models import ValidationResult
from app.ratios.catalogue import CATALOGUE_VERSION, RATIO_CATALOGUE, RatioDefinition
from app.ratios.models import RatioResult
from app.ratios.schemas import RatioHistoryEntry, RatioResultRead
from app.securities.models import Company
from app.securities.service import NotFoundError, ValidationDomainError

_RATIO_QUANT = Decimal("0.000001")
_TWO = Decimal("2")


def _extract_inputs(
    defn: RatioDefinition,
    curr_items: dict[tuple[str, str], FinancialLineItem],
) -> tuple[dict[str, FinancialLineItem], list[str]]:
    present: dict[str, FinancialLineItem] = {}
    missing: list[str] = []
    for stmt_type, metric_key in defn.required_metrics:
        item = curr_items.get((stmt_type, metric_key))
        if item is None or item.reported_value is None:
            missing.append(f"{stmt_type}.{metric_key}")
        else:
            present[metric_key] = item
    return present, missing


def _compute_num_den(
    defn: RatioDefinition,
    curr_vals: dict[str, FinancialLineItem],
    prior_vals: dict[str, FinancialLineItem] | None,
) -> tuple[Decimal, Decimal, str, dict[str, Any]]:
    """Compute (numerator, denominator, method, inputs_meta) using Decimal only."""
    rid = defn.ratio_id
    meta: dict[str, Any] = {
        "metrics": {
            k: {"value": str(v.reported_value), "unit": v.unit} for k, v in curr_vals.items()
        }
    }

    def _avg_or_close(key: str) -> tuple[Decimal, bool]:
        curr_v = curr_vals[key].reported_value
        assert curr_v is not None
        if prior_vals is not None and key in prior_vals:
            p_item = prior_vals[key]
            if p_item.reported_value is not None and p_item.unit == curr_vals[key].unit:
                avg_v = (p_item.reported_value + curr_v) / _TWO
                meta.setdefault("opening_metrics", {})[key] = {
                    "value": str(p_item.reported_value),
                    "unit": p_item.unit,
                }
                return avg_v, True
        return curr_v, False

    if rid == "gross_profit_margin":
        return (
            curr_vals["gross_profit"].reported_value,  # type: ignore[return-value]
            curr_vals["revenue_from_operations"].reported_value,  # type: ignore[return-value]
            "flow",
            meta,
        )
    if rid == "operating_profit_margin":
        return (
            curr_vals["ebit"].reported_value,  # type: ignore[return-value]
            curr_vals["revenue_from_operations"].reported_value,  # type: ignore[return-value]
            "flow",
            meta,
        )
    if rid == "net_profit_margin":
        return (
            curr_vals["profit_after_tax"].reported_value,  # type: ignore[return-value]
            curr_vals["revenue_from_operations"].reported_value,  # type: ignore[return-value]
            "flow",
            meta,
        )
    if rid == "roa":
        den, used_avg = _avg_or_close("total_assets")
        return (
            curr_vals["profit_after_tax"].reported_value,  # type: ignore[return-value]
            den,
            "average_balance" if used_avg else "point_in_time",
            meta,
        )
    if rid == "roe":
        den, used_avg = _avg_or_close("total_equity")
        return (
            curr_vals["profit_after_tax"].reported_value,  # type: ignore[return-value]
            den,
            "average_balance" if used_avg else "point_in_time",
            meta,
        )
    if rid == "roce":
        assets_val, used_avg_a = _avg_or_close("total_assets")
        liab_val, used_avg_l = _avg_or_close("current_liabilities")
        if used_avg_a and used_avg_l:
            den = assets_val - liab_val
            method = "average_balance"
        else:
            ca = curr_vals["total_assets"].reported_value
            cl = curr_vals["current_liabilities"].reported_value
            assert ca is not None and cl is not None
            den = ca - cl
            method = "point_in_time"
            meta.pop("opening_metrics", None)
        return curr_vals["ebit"].reported_value, den, method, meta  # type: ignore[return-value]
    if rid == "current_ratio":
        return (
            curr_vals["current_assets"].reported_value,  # type: ignore[return-value]
            curr_vals["current_liabilities"].reported_value,  # type: ignore[return-value]
            "point_in_time",
            meta,
        )
    if rid == "quick_ratio":
        ca = curr_vals["current_assets"].reported_value
        inv = curr_vals["inventories"].reported_value
        cl = curr_vals["current_liabilities"].reported_value
        assert ca is not None and inv is not None and cl is not None
        return ca - inv, cl, "point_in_time", meta
    if rid == "cash_ratio":
        return (
            curr_vals["cash_and_equivalents"].reported_value,  # type: ignore[return-value]
            curr_vals["current_liabilities"].reported_value,  # type: ignore[return-value]
            "point_in_time",
            meta,
        )
    if rid == "debt_to_equity":
        return (
            curr_vals["total_debt"].reported_value,  # type: ignore[return-value]
            curr_vals["total_equity"].reported_value,  # type: ignore[return-value]
            "point_in_time",
            meta,
        )
    if rid == "debt_ratio":
        return (
            curr_vals["total_debt"].reported_value,  # type: ignore[return-value]
            curr_vals["total_assets"].reported_value,  # type: ignore[return-value]
            "point_in_time",
            meta,
        )
    if rid == "interest_coverage":
        return (
            curr_vals["ebit"].reported_value,  # type: ignore[return-value]
            curr_vals["finance_costs"].reported_value,  # type: ignore[return-value]
            "flow",
            meta,
        )
    if rid == "asset_turnover":
        den, used_avg = _avg_or_close("total_assets")
        return (
            curr_vals["revenue_from_operations"].reported_value,  # type: ignore[return-value]
            den,
            "average_balance" if used_avg else "point_in_time",
            meta,
        )
    if rid == "inventory_turnover":
        den, used_avg = _avg_or_close("inventories")
        return (
            curr_vals["cost_of_goods_sold"].reported_value,  # type: ignore[return-value]
            den,
            "average_balance" if used_avg else "point_in_time",
            meta,
        )
    if rid == "receivables_turnover":
        den, used_avg = _avg_or_close("trade_receivables")
        return (
            curr_vals["revenue_from_operations"].reported_value,  # type: ignore[return-value]
            den,
            "average_balance" if used_avg else "point_in_time",
            meta,
        )
    if rid == "eps":
        return (
            curr_vals["profit_after_tax"].reported_value,  # type: ignore[return-value]
            curr_vals["weighted_average_diluted_shares"].reported_value,  # type: ignore[return-value]
            "flow",
            meta,
        )
    raise ValueError(f"unhandled ratio_id: {rid}")


def calculate_ratios_for_period(
    db: Session,
    period_id: UUID,
) -> list[RatioResult]:
    """Calculate all catalogue ratios for one financial period with T10 quality gating."""
    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.id == period_id)
    )
    period = db.scalars(stmt).unique().one_or_none()
    if period is None:
        raise NotFoundError(f"financial period {period_id} not found")

    validations = list(
        db.scalars(
            select(ValidationResult).where(ValidationResult.financial_period_id == period.id)
        ).all()
    )
    if not validations:
        validations = quality_service.validate_financial_period(db, period.id)

    blocking_failures = {
        v.rule_id: v
        for v in validations
        if v.status == "failed" and v.severity == "error"
    }
    warnings = [
        {"rule_id": v.rule_id, "explanation": v.explanation}
        for v in validations
        if v.severity == "warning"
    ]
    validation_refs_base = {
        "validation_result_ids": [str(v.id) for v in validations],
        "warnings": warnings,
    }

    prior_period = db.scalars(
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(
            FinancialPeriod.company_id == period.company_id,
            FinancialPeriod.reporting_basis == period.reporting_basis,
            FinancialPeriod.reporting_frequency == period.reporting_frequency,
            FinancialPeriod.currency == period.currency,
            FinancialPeriod.period_end < period.period_end,
        )
        .order_by(FinancialPeriod.period_end.desc())
        .limit(1)
    ).unique().one_or_none()

    curr_items = {(i.statement_type, i.metric_key): i for i in period.line_items}
    prior_items = (
        {i.metric_key: i for i in prior_period.line_items} if prior_period is not None else None
    )

    calculated_at = datetime.now(UTC)
    results: list[RatioResult] = []

    for defn in RATIO_CATALOGUE:
        blocked_by = [r for r in defn.blocking_rules if r in blocking_failures]
        if blocked_by:
            results.append(
                RatioResult(
                    company_id=period.company_id,
                    financial_period_id=period.id,
                    ratio_id=defn.ratio_id,
                    category=defn.category,
                    ratio_value=None,
                    status="blocked_by_quality",
                    calculation_method=defn.default_method,
                    period_frequency=period.reporting_frequency,
                    reporting_basis=period.reporting_basis,
                    currency=period.currency,
                    unit=defn.unit,
                    inputs_json={"blocked_by_rules": blocked_by},
                    validation_refs_json=validation_refs_base,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation=f"blocked by T10 quality error(s): {', '.join(blocked_by)}",
                    calculated_at=calculated_at,
                )
            )
            continue

        present, missing = _extract_inputs(defn, curr_items)
        if missing:
            results.append(
                RatioResult(
                    company_id=period.company_id,
                    financial_period_id=period.id,
                    ratio_id=defn.ratio_id,
                    category=defn.category,
                    ratio_value=None,
                    status="insufficient_data",
                    calculation_method=defn.default_method,
                    period_frequency=period.reporting_frequency,
                    reporting_basis=period.reporting_basis,
                    currency=period.currency,
                    unit=defn.unit,
                    inputs_json={"missing_metrics": missing},
                    validation_refs_json=validation_refs_base,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation=f"missing or null input metric(s): {', '.join(missing)}",
                    calculated_at=calculated_at,
                )
            )
            continue

        units = {item.unit for item in present.values()}
        if len(units) > 1:
            results.append(
                RatioResult(
                    company_id=period.company_id,
                    financial_period_id=period.id,
                    ratio_id=defn.ratio_id,
                    category=defn.category,
                    ratio_value=None,
                    status="insufficient_data",
                    calculation_method=defn.default_method,
                    period_frequency=period.reporting_frequency,
                    reporting_basis=period.reporting_basis,
                    currency=period.currency,
                    unit=defn.unit,
                    inputs_json={"incompatible_units": sorted(units)},
                    validation_refs_json=validation_refs_base,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation=f"incompatible input units: {', '.join(sorted(units))}",
                    calculated_at=calculated_at,
                )
            )
            continue

        num, den, method, inputs_meta = _compute_num_den(defn, present, prior_items)
        if prior_period is not None and method == "average_balance":
            inputs_meta["prior_period_id"] = str(prior_period.id)

        if den == Decimal("0"):
            results.append(
                RatioResult(
                    company_id=period.company_id,
                    financial_period_id=period.id,
                    ratio_id=defn.ratio_id,
                    category=defn.category,
                    ratio_value=None,
                    status="not_calculable",
                    calculation_method=method,
                    period_frequency=period.reporting_frequency,
                    reporting_basis=period.reporting_basis,
                    currency=period.currency,
                    unit=defn.unit,
                    inputs_json=inputs_meta,
                    validation_refs_json=validation_refs_base,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation="denominator is zero; ratio is not calculable",
                    calculated_at=calculated_at,
                )
            )
            continue

        ratio_val = (num / den).quantize(_RATIO_QUANT, rounding=ROUND_HALF_UP)
        note: str | None = None
        if den < Decimal("0"):
            note = "denominator is negative; interpret ratio alongside capital structure"

        results.append(
            RatioResult(
                company_id=period.company_id,
                financial_period_id=period.id,
                ratio_id=defn.ratio_id,
                category=defn.category,
                ratio_value=ratio_val,
                status="calculated",
                calculation_method=method,
                period_frequency=period.reporting_frequency,
                reporting_basis=period.reporting_basis,
                currency=period.currency,
                unit=defn.unit,
                inputs_json=inputs_meta,
                validation_refs_json=validation_refs_base,
                catalogue_version=CATALOGUE_VERSION,
                explanation=note,
                calculated_at=calculated_at,
            )
        )

    db.execute(
        delete(RatioResult).where(
            RatioResult.financial_period_id == period.id,
            RatioResult.catalogue_version == CATALOGUE_VERSION,
        )
    )
    for res in results:
        db.add(res)
    db.commit()
    for res in results:
        db.refresh(res)
    return results


def calculate_ratios_for_company(db: Session, company_id: UUID) -> list[RatioResult]:
    """Calculate ratios across all financial periods for a company."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    periods = list(
        db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == company_id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    all_results: list[RatioResult] = []
    for period in periods:
        all_results.extend(calculate_ratios_for_period(db, period.id))
    return all_results


def get_period_ratios(
    db: Session,
    period_id: UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[RatioResult]:
    """Retrieve stored ratio results for a financial period."""
    if db.get(FinancialPeriod, period_id) is None:
        raise NotFoundError(f"financial period {period_id} not found")
    stmt = (
        select(RatioResult)
        .where(RatioResult.financial_period_id == period_id)
        .order_by(RatioResult.category.asc(), RatioResult.ratio_id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt).all())


def query_company_ratio_history(
    db: Session,
    company_id: UUID,
    ratio_id: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    reporting_basis: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[RatioHistoryEntry]:
    """Query a company's ratio history by ratio_id, date range, and reporting_basis."""
    if start_date and end_date and end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    stmt = (
        select(RatioResult, FinancialPeriod)
        .join(FinancialPeriod, RatioResult.financial_period_id == FinancialPeriod.id)
        .where(RatioResult.company_id == company_id)
        .order_by(FinancialPeriod.period_end.asc(), RatioResult.ratio_id.asc())
    )
    if ratio_id is not None:
        stmt = stmt.where(RatioResult.ratio_id == ratio_id)
    if start_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end >= start_date)
    if end_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end <= end_date)
    if reporting_basis is not None:
        stmt = stmt.where(RatioResult.reporting_basis == reporting_basis)

    rows = db.execute(stmt.limit(limit).offset(offset)).all()
    return [
        RatioHistoryEntry(
            period_start=period.period_start,
            period_end=period.period_end,
            fiscal_year=period.fiscal_year,
            ratio=RatioResultRead.model_validate(ratio),
        )
        for ratio, period in rows
    ]
