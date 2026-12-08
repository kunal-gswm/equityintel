"""Deterministic financial data quality and validation service."""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.provenance import service as provenance_service
from app.provenance.models import DataSource, SourceRetrieval
from app.quality import rules
from app.quality.models import ValidationResult
from app.quality.rules import QualityThresholds
from app.quality.schemas import ValidationResultRead, ValidationSummaryRead
from app.securities.models import Company
from app.securities.service import NotFoundError


def _build_result(
    *,
    entity_type: str,
    entity_id: UUID,
    company_id: UUID,
    financial_period_id: UUID | None,
    financial_line_item_id: UUID | None,
    rule_id: str,
    rule_set_id: str,
    severity: str,
    status: str,
    explanation: str,
    observed_json: dict[str, Any] | None = None,
    expected_json: dict[str, Any] | None = None,
    validated_at: datetime,
) -> ValidationResult:
    return ValidationResult(
        entity_type=entity_type,
        entity_id=entity_id,
        company_id=company_id,
        financial_period_id=financial_period_id,
        financial_line_item_id=financial_line_item_id,
        rule_id=rule_id,
        rule_set_id=rule_set_id,
        severity=severity,
        status=status,
        explanation=explanation,
        observed_json=observed_json,
        expected_json=expected_json,
        validated_at=validated_at,
    )


def _check_reconciliation(
    *,
    period: FinancialPeriod,
    items_by_key: dict[tuple[str, str], FinancialLineItem],
    statement_type: str,
    required_keys: tuple[str, ...],
    optional_keys: tuple[str, ...] = (),
    rule_id: str,
    thresholds: QualityThresholds,
    abs_tol: Decimal,
    rel_tol: Decimal,
    compute_sides: Any,
    expected_desc: str,
    validated_at: datetime,
) -> ValidationResult:
    """Evaluate a deterministic arithmetic identity when required components are present."""
    present: dict[str, FinancialLineItem] = {}
    missing: list[str] = []
    for key in required_keys:
        item = items_by_key.get((statement_type, key))
        if item is None or item.reported_value is None:
            missing.append(key)
        else:
            present[key] = item

    if missing:
        return _build_result(
            entity_type="financial_period",
            entity_id=period.id,
            company_id=period.company_id,
            financial_period_id=period.id,
            financial_line_item_id=None,
            rule_id=rule_id,
            rule_set_id=thresholds.rule_set_id,
            severity="info",
            status="insufficient_data",
            explanation=f"missing or null component(s) for {rule_id}: {', '.join(missing)}",
            observed_json={"missing_keys": missing},
            expected_json={"condition": expected_desc},
            validated_at=validated_at,
        )

    for key in optional_keys:
        item = items_by_key.get((statement_type, key))
        if item is not None and item.reported_value is not None:
            present[key] = item

    units = {item.unit for item in present.values()}
    if len(units) > 1:
        return _build_result(
            entity_type="financial_period",
            entity_id=period.id,
            company_id=period.company_id,
            financial_period_id=period.id,
            financial_line_item_id=None,
            rule_id=rule_id,
            rule_set_id=thresholds.rule_set_id,
            severity="warning",
            status="insufficient_data",
            explanation=f"incompatible units across components for {rule_id}: {sorted(units)}",
            observed_json={"units": sorted(units)},
            expected_json={"condition": "matching units across reconciled components"},
            validated_at=validated_at,
        )

    lhs, rhs = compute_sides(present)
    diff = abs(lhs - rhs)
    allowed_tol = max(abs_tol, rel_tol * max(abs(lhs), abs(rhs)))
    passed = diff <= allowed_tol
    unit = next(iter(units))

    return _build_result(
        entity_type="financial_period",
        entity_id=period.id,
        company_id=period.company_id,
        financial_period_id=period.id,
        financial_line_item_id=None,
        rule_id=rule_id,
        rule_set_id=thresholds.rule_set_id,
        severity="info" if passed else "error",
        status="passed" if passed else "failed",
        explanation=(
            f"{expected_desc} reconciled within tolerance (diff={diff} {unit})"
            if passed
            else f"{expected_desc} mismatch: lhs={lhs}, rhs={rhs}, diff={diff} > tol={allowed_tol}"
        ),
        observed_json={
            "lhs": str(lhs),
            "rhs": str(rhs),
            "diff": str(diff),
            "unit": unit,
        },
        expected_json={
            "condition": expected_desc,
            "abs_tolerance": str(abs_tol),
            "rel_tolerance": str(rel_tol),
            "effective_tolerance": str(allowed_tol),
        },
        validated_at=validated_at,
    )


def _evaluate_period_checks(
    db: Session,
    period: FinancialPeriod,
    thresholds: QualityThresholds,
    validated_at: datetime,
) -> list[ValidationResult]:
    results: list[ValidationResult] = []

    # 1. Structural: period duration
    duration_days = (period.period_end - period.period_start).days + 1
    min_days, max_days = thresholds.duration_bounds(period.reporting_frequency)
    duration_ok = min_days <= duration_days <= max_days
    results.append(
        _build_result(
            entity_type="financial_period",
            entity_id=period.id,
            company_id=period.company_id,
            financial_period_id=period.id,
            financial_line_item_id=None,
            rule_id=rules.STR_PERIOD_DURATION,
            rule_set_id=thresholds.rule_set_id,
            severity="info" if duration_ok else "warning",
            status="passed" if duration_ok else "failed",
            explanation=(
                f"period duration {duration_days}d is within {period.reporting_frequency} bounds"
                if duration_ok
                else f"unusual {period.reporting_frequency} duration: {duration_days}d "
                f"(expected {min_days}-{max_days}d)"
            ),
            observed_json={"duration_days": duration_days, "frequency": period.reporting_frequency},
            expected_json={"min_days": min_days, "max_days": max_days},
            validated_at=validated_at,
        )
    )

    # 2. Structural: line items present & null disclosures
    items = period.line_items
    if not items:
        results.append(
            _build_result(
                entity_type="financial_period",
                entity_id=period.id,
                company_id=period.company_id,
                financial_period_id=period.id,
                financial_line_item_id=None,
                rule_id=rules.STR_LINE_ITEMS_PRESENT,
                rule_set_id=thresholds.rule_set_id,
                severity="warning",
                status="insufficient_data",
                explanation="no financial line items recorded for this period",
                observed_json={"line_item_count": 0},
                expected_json={"min_line_items": 1},
                validated_at=validated_at,
            )
        )
    else:
        results.append(
            _build_result(
                entity_type="financial_period",
                entity_id=period.id,
                company_id=period.company_id,
                financial_period_id=period.id,
                financial_line_item_id=None,
                rule_id=rules.STR_LINE_ITEMS_PRESENT,
                rule_set_id=thresholds.rule_set_id,
                severity="info",
                status="passed",
                explanation=f"{len(items)} line item(s) recorded",
                observed_json={"line_item_count": len(items)},
                validated_at=validated_at,
            )
        )

    null_items = [i for i in items if i.reported_value is None]
    if null_items:
        results.append(
            _build_result(
                entity_type="financial_period",
                entity_id=period.id,
                company_id=period.company_id,
                financial_period_id=period.id,
                financial_line_item_id=None,
                rule_id=rules.STR_NULL_LINE_ITEMS,
                rule_set_id=thresholds.rule_set_id,
                severity="info",
                status="insufficient_data",
                explanation=f"{len(null_items)} line item(s) have missing (null) reported_value",
                observed_json={"null_metric_keys": [i.metric_key for i in null_items]},
                validated_at=validated_at,
            )
        )

    # 3. Statement arithmetic checks
    items_by_key = {(i.statement_type, i.metric_key): i for i in items}

    results.append(
        _check_reconciliation(
            period=period,
            items_by_key=items_by_key,
            statement_type="income_statement",
            required_keys=("revenue_from_operations", "other_income", "total_income"),
            rule_id=rules.FIN_IS_TOTAL_INCOME,
            thresholds=thresholds,
            abs_tol=thresholds.income_stmt_abs_tolerance,
            rel_tol=thresholds.income_stmt_rel_tolerance,
            compute_sides=lambda p: (
                p["total_income"].reported_value,
                p["revenue_from_operations"].reported_value + p["other_income"].reported_value,
            ),
            expected_desc="total_income ≈ revenue_from_operations + other_income",
            validated_at=validated_at,
        )
    )
    results.append(
        _check_reconciliation(
            period=period,
            items_by_key=items_by_key,
            statement_type="income_statement",
            required_keys=("total_income", "total_expenses", "profit_before_tax"),
            rule_id=rules.FIN_IS_PROFIT_BEFORE_TAX,
            thresholds=thresholds,
            abs_tol=thresholds.income_stmt_abs_tolerance,
            rel_tol=thresholds.income_stmt_rel_tolerance,
            compute_sides=lambda p: (
                p["profit_before_tax"].reported_value,
                p["total_income"].reported_value - p["total_expenses"].reported_value,
            ),
            expected_desc="profit_before_tax ≈ total_income - total_expenses",
            validated_at=validated_at,
        )
    )
    results.append(
        _check_reconciliation(
            period=period,
            items_by_key=items_by_key,
            statement_type="balance_sheet",
            required_keys=("total_assets", "total_equity_and_liabilities"),
            rule_id=rules.FIN_BS_ACCOUNTING_IDENTITY,
            thresholds=thresholds,
            abs_tol=thresholds.balance_sheet_abs_tolerance,
            rel_tol=thresholds.balance_sheet_rel_tolerance,
            compute_sides=lambda p: (
                p["total_assets"].reported_value,
                p["total_equity_and_liabilities"].reported_value,
            ),
            expected_desc="total_assets ≈ total_equity_and_liabilities",
            validated_at=validated_at,
        )
    )
    results.append(
        _check_reconciliation(
            period=period,
            items_by_key=items_by_key,
            statement_type="cash_flow",
            required_keys=(
                "operating_cash_flow",
                "investing_cash_flow",
                "financing_cash_flow",
                "net_change_in_cash",
            ),
            optional_keys=("fx_effect_on_cash",),
            rule_id=rules.FIN_CF_NET_CHANGE,
            thresholds=thresholds,
            abs_tol=thresholds.cash_flow_abs_tolerance,
            rel_tol=thresholds.cash_flow_rel_tolerance,
            compute_sides=lambda p: (
                p["net_change_in_cash"].reported_value,
                p["operating_cash_flow"].reported_value
                + p["investing_cash_flow"].reported_value
                + p["financing_cash_flow"].reported_value
                + (
                    p["fx_effect_on_cash"].reported_value
                    if "fx_effect_on_cash" in p
                    else Decimal("0")
                ),
            ),
            expected_desc=(
                "net_change_in_cash ≈ operating_cash_flow + investing_cash_flow "
                "+ financing_cash_flow (+ fx_effect_on_cash)"
            ),
            validated_at=validated_at,
        )
    )

    # 4. Provenance and freshness checks
    source = db.get(DataSource, period.data_source_id)
    retrieval = db.get(SourceRetrieval, period.retrieval_id)

    if source is not None:
        lic = source.licensing_status
        if lic == "permitted":
            lic_sev, lic_stat = "info", "passed"
        elif lic in ("unknown", "restricted"):
            lic_sev, lic_stat = "warning", "passed"
        else:
            lic_sev, lic_stat = "error", "failed"
        results.append(
            _build_result(
                entity_type="financial_period",
                entity_id=period.id,
                company_id=period.company_id,
                financial_period_id=period.id,
                financial_line_item_id=None,
                rule_id=rules.PRV_LICENSING_STATUS,
                rule_set_id=thresholds.rule_set_id,
                severity=lic_sev,
                status=lic_stat,
                explanation=f"source '{source.provider_name}' licensing_status is '{lic}'",
                observed_json={"licensing_status": lic, "provider_name": source.provider_name},
                validated_at=validated_at,
            )
        )

    pub_missing = period.published_at is None
    results.append(
        _build_result(
            entity_type="financial_period",
            entity_id=period.id,
            company_id=period.company_id,
            financial_period_id=period.id,
            financial_line_item_id=None,
            rule_id=rules.PRV_PUBLICATION_DATE,
            rule_set_id=thresholds.rule_set_id,
            severity="warning" if pub_missing else "info",
            status="insufficient_data" if pub_missing else "passed",
            explanation=(
                "publication timestamp is unknown (published_at is null)"
                if pub_missing
                else f"published_at recorded: {period.published_at}"
            ),
            observed_json={
                "published_at": period.published_at.isoformat() if period.published_at else None
            },
            validated_at=validated_at,
        )
    )

    if source is not None and retrieval is not None:
        is_stale, freshness_status = provenance_service.evaluate_freshness(
            retrieval, source, as_of=validated_at
        )
        if retrieval.retrieval_status == "failed":
            ret_sev, ret_stat = "error", "failed"
            ret_msg = f"underlying source retrieval failed: {retrieval.error_detail}"
        elif is_stale:
            ret_sev, ret_stat = "warning", "failed"
            ret_msg = "source retrieval is stale relative to expected_freshness_hours"
        else:
            ret_sev, ret_stat = "info", "passed"
            ret_msg = (
                f"retrieval status='{retrieval.retrieval_status}', freshness='{freshness_status}'"
            )
        results.append(
            _build_result(
                entity_type="financial_period",
                entity_id=period.id,
                company_id=period.company_id,
                financial_period_id=period.id,
                financial_line_item_id=None,
                rule_id=rules.PRV_RETRIEVAL_STATUS,
                rule_set_id=thresholds.rule_set_id,
                severity=ret_sev,
                status=ret_stat,
                explanation=ret_msg,
                observed_json={
                    "retrieval_status": retrieval.retrieval_status,
                    "freshness_status": freshness_status,
                    "is_stale": is_stale,
                },
                validated_at=validated_at,
            )
        )

    return results


def _evaluate_cross_period_checks(
    company_id: UUID,
    periods: list[FinancialPeriod],
    thresholds: QualityThresholds,
    validated_at: datetime,
) -> list[ValidationResult]:
    results: list[ValidationResult] = []
    grouped: dict[tuple[str, str], list[FinancialPeriod]] = defaultdict(list)
    for p in periods:
        grouped[(p.reporting_basis, p.reporting_frequency)].append(p)

    for (basis, freq), series in sorted(grouped.items()):
        ordered = sorted(series, key=lambda p: p.period_end)
        max_gap = thresholds.max_gap_days(freq)

        for idx in range(1, len(ordered)):
            prev_p = ordered[idx - 1]
            curr_p = ordered[idx]
            gap_days = (curr_p.period_end - prev_p.period_end).days
            if gap_days > max_gap:
                results.append(
                    _build_result(
                        entity_type="company",
                        entity_id=company_id,
                        company_id=company_id,
                        financial_period_id=curr_p.id,
                        financial_line_item_id=None,
                        rule_id=rules.XPR_PERIOD_GAP,
                        rule_set_id=thresholds.rule_set_id,
                        severity="warning",
                        status="failed",
                        explanation=(
                            f"gap of {gap_days}d between {prev_p.period_end} and "
                            f"{curr_p.period_end} for {basis}/{freq} (max expected {max_gap}d)"
                        ),
                        observed_json={
                            "basis": basis,
                            "frequency": freq,
                            "gap_days": gap_days,
                            "prev_period_end": prev_p.period_end.isoformat(),
                            "curr_period_end": curr_p.period_end.isoformat(),
                        },
                        expected_json={"max_gap_days": max_gap},
                        validated_at=validated_at,
                    )
                )

            prev_items = {(i.statement_type, i.metric_key): i for i in prev_p.line_items}
            curr_items = {(i.statement_type, i.metric_key): i for i in curr_p.line_items}
            for key in sorted(set(prev_items) & set(curr_items)):
                prev_item = prev_items[key]
                curr_item = curr_items[key]
                if prev_item.reported_value is None or curr_item.reported_value is None:
                    continue
                if prev_p.currency != curr_p.currency or prev_item.unit != curr_item.unit:
                    results.append(
                        _build_result(
                            entity_type="company",
                            entity_id=company_id,
                            company_id=company_id,
                            financial_period_id=curr_p.id,
                            financial_line_item_id=curr_item.id,
                            rule_id=rules.XPR_LARGE_CHANGE,
                            rule_set_id=thresholds.rule_set_id,
                            severity="info",
                            status="insufficient_data",
                            explanation=(
                                f"skipped cross-period comparison for {key[1]} due to "
                                f"incompatible currency/unit ({prev_p.currency}/{prev_item.unit} "
                                f"vs {curr_p.currency}/{curr_item.unit})"
                            ),
                            observed_json={
                                "metric_key": key[1],
                                "prev_currency": prev_p.currency,
                                "curr_currency": curr_p.currency,
                                "prev_unit": prev_item.unit,
                                "curr_unit": curr_item.unit,
                            },
                            validated_at=validated_at,
                        )
                    )
                    continue

                if prev_item.reported_value == 0:
                    continue
                rel_change = abs(curr_item.reported_value - prev_item.reported_value) / abs(
                    prev_item.reported_value
                )
                if rel_change > thresholds.yoy_change_warning_threshold:
                    results.append(
                        _build_result(
                            entity_type="company",
                            entity_id=company_id,
                            company_id=company_id,
                            financial_period_id=curr_p.id,
                            financial_line_item_id=curr_item.id,
                            rule_id=rules.XPR_LARGE_CHANGE,
                            rule_set_id=thresholds.rule_set_id,
                            severity="warning",
                            status="failed",
                            explanation=(
                                f"large change in {key[1]} ({basis}/{freq}): "
                                f"{prev_item.reported_value} -> {curr_item.reported_value} "
                                f"({(rel_change * Decimal('100')).quantize(Decimal('0.01'))}%)"
                            ),
                            observed_json={
                                "metric_key": key[1],
                                "basis": basis,
                                "frequency": freq,
                                "prev_value": str(prev_item.reported_value),
                                "curr_value": str(curr_item.reported_value),
                                "relative_change": str(rel_change),
                            },
                            expected_json={
                                "max_relative_change": str(thresholds.yoy_change_warning_threshold)
                            },
                            validated_at=validated_at,
                        )
                    )

    return results


def validate_financial_period(
    db: Session,
    period_id: UUID,
    thresholds: QualityThresholds | None = None,
) -> list[ValidationResult]:
    """Run deterministic quality validation for a single financial period."""
    resolved = thresholds or QualityThresholds()
    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.id == period_id)
    )
    period = db.scalars(stmt).unique().one_or_none()
    if period is None:
        raise NotFoundError(f"financial period {period_id} not found")

    validated_at = datetime.now(UTC)
    results = _evaluate_period_checks(db, period, resolved, validated_at)

    db.execute(
        delete(ValidationResult).where(
            ValidationResult.entity_type == "financial_period",
            ValidationResult.entity_id == period.id,
            ValidationResult.rule_set_id == resolved.rule_set_id,
        )
    )
    for res in results:
        db.add(res)
    db.commit()
    for res in results:
        db.refresh(res)
    return results


def validate_company_financials(
    db: Session,
    company_id: UUID,
    thresholds: QualityThresholds | None = None,
) -> ValidationSummaryRead:
    """Run validation for all financial periods of a company plus cross-period checks."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    resolved = thresholds or QualityThresholds()
    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.company_id == company_id)
        .order_by(FinancialPeriod.period_end.asc())
    )
    periods = list(db.scalars(stmt).unique().all())

    validated_at = datetime.now(UTC)
    all_results: list[ValidationResult] = []

    for period in periods:
        db.execute(
            delete(ValidationResult).where(
                ValidationResult.entity_type == "financial_period",
                ValidationResult.entity_id == period.id,
                ValidationResult.rule_set_id == resolved.rule_set_id,
            )
        )
        all_results.extend(_evaluate_period_checks(db, period, resolved, validated_at))

    db.execute(
        delete(ValidationResult).where(
            ValidationResult.entity_type == "company",
            ValidationResult.entity_id == company_id,
            ValidationResult.rule_set_id == resolved.rule_set_id,
        )
    )
    all_results.extend(_evaluate_cross_period_checks(company_id, periods, resolved, validated_at))

    for res in all_results:
        db.add(res)
    db.commit()
    for res in all_results:
        db.refresh(res)

    return _build_summary(company_id, resolved.rule_set_id, all_results, all_results)


def get_period_validation_results(
    db: Session,
    period_id: UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[ValidationResult]:
    """Return validation results for a financial period."""
    if db.get(FinancialPeriod, period_id) is None:
        raise NotFoundError(f"financial period {period_id} not found")
    stmt = (
        select(ValidationResult)
        .where(ValidationResult.financial_period_id == period_id)
        .order_by(ValidationResult.rule_id.asc(), ValidationResult.created_at.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt).all())


def get_company_quality_summary(
    db: Session,
    company_id: UUID,
    limit: int = 100,
    offset: int = 0,
) -> ValidationSummaryRead:
    """Return aggregated company-level data quality summary and paginated results."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    all_rows = list(
        db.scalars(
            select(ValidationResult)
            .where(ValidationResult.company_id == company_id)
            .order_by(
                ValidationResult.entity_type.asc(),
                ValidationResult.rule_id.asc(),
                ValidationResult.created_at.asc(),
            )
        ).all()
    )
    page = all_rows[offset : offset + limit]
    return _build_summary(company_id, rules.RULE_SET_ID, all_rows, page)


def _build_summary(
    company_id: UUID,
    rule_set_id: str,
    all_rows: list[ValidationResult],
    page_rows: list[ValidationResult],
) -> ValidationSummaryRead:
    return ValidationSummaryRead(
        company_id=company_id,
        rule_set_id=rule_set_id,
        total_checks=len(all_rows),
        passed_count=sum(1 for r in all_rows if r.status == "passed"),
        failed_count=sum(1 for r in all_rows if r.status == "failed"),
        insufficient_data_count=sum(1 for r in all_rows if r.status == "insufficient_data"),
        info_count=sum(1 for r in all_rows if r.severity == "info"),
        warning_count=sum(1 for r in all_rows if r.severity == "warning"),
        error_count=sum(1 for r in all_rows if r.severity == "error"),
        results=[ValidationResultRead.model_validate(r) for r in page_rows],
    )
