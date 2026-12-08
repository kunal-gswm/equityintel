"""Deterministic Stage-1 valuation engine implementing ADR-0012."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.corporate_actions.models import CorporateAction
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource, SourceRetrieval
from app.quality import rules as quality_rules
from app.quality.models import ValidationResult
from app.sector_templates import service as sector_template_service
from app.securities.models import Security
from app.securities.service import NotFoundError, ValidationDomainError
from app.valuations.catalogue import FORMULA_VERSION, VALUATION_METHOD_CATALOGUE
from app.valuations.models import ValuationRun
from app.valuations.schemas import ValuationCalculateRequest, ValuationMethodInfoRead

_ZERO = Decimal("0")
_ONE = Decimal("1")
_HALF = Decimal("0.5")
_VAL_QUANT = Decimal("0.0001")
_MULT_QUANT = Decimal("0.000001")
_ROIC_TOL = Decimal("0.001")
_WEIGHT_TOL = Decimal("0.0001")
_MAX_TAX = Decimal("0.60")
_SENS_DELTAS = (
    Decimal("-0.01"),
    Decimal("-0.005"),
    Decimal("0"),
    Decimal("0.005"),
    Decimal("0.01"),
)

_PROVENANCE_BLOCKERS = (
    quality_rules.PRV_RETRIEVAL_STATUS,
    quality_rules.PRV_LICENSING_STATUS,
)
_METHOD_BLOCKERS: dict[str, tuple[str, ...]] = {
    "pe": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_IS_TOTAL_INCOME,
        quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
    ),
    "pb": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
    ),
    "fcff_dcf": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_IS_TOTAL_INCOME,
        quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
    ),
    "residual_income": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
    ),
}
_WARNING_RULES = frozenset(
    {
        quality_rules.PRV_PUBLICATION_DATE,
        quality_rules.STR_PERIOD_DURATION,
        quality_rules.XPR_PERIOD_GAP,
        quality_rules.XPR_LARGE_CHANGE,
    }
)
_LENDER_ASSET_QUALITY_KEYS = (
    ("balance_sheet", "gross_npa"),
    ("balance_sheet", "net_npa"),
    ("balance_sheet", "capital_adequacy_ratio"),
)


def list_valuation_methods() -> list[ValuationMethodInfoRead]:
    """Return Stage-1 and deferred Stage-2 valuation methods."""
    return [
        ValuationMethodInfoRead(
            method_id=m.method_id,
            name=m.name,
            stage=m.stage,
            formula_version=m.formula_version,
            formula_summary=m.formula_summary,
            notes=m.notes,
        )
        for m in VALUATION_METHOD_CATALOGUE
    ]


def _q_val(value: Decimal) -> Decimal:
    return value.quantize(_VAL_QUANT, rounding=ROUND_HALF_UP)


def _q_mult(value: Decimal) -> Decimal:
    return value.quantize(_MULT_QUANT, rounding=ROUND_HALF_UP)


def _to_decimal(raw: Any, field_name: str) -> Decimal:
    if raw is None or isinstance(raw, bool):
        raise ValidationDomainError(f"Assumption '{field_name}' must be a valid decimal.")
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationDomainError(
            f"Assumption '{field_name}' is not a valid decimal: {raw!r}"
        ) from exc


def _hash_assumptions(assumptions: dict[str, Any]) -> str:
    canonical = json.dumps(assumptions, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _persist_run(
    db: Session,
    *,
    company_id: UUID,
    security_id: UUID | None,
    financial_period_id: UUID | None,
    template_assignment_id: UUID | None,
    template_id: str,
    template_revision: str,
    suitability_tier: str,
    method_id: str,
    valuation_date: date,
    price_date: date | None = None,
    period_end: date | None = None,
    published_at: datetime | None = None,
    adjustment_policy: str | None = None,
    currency: str = "INR",
    status: str,
    enterprise_value: Decimal | None = None,
    equity_value: Decimal | None = None,
    intrinsic_value_per_share: Decimal | None = None,
    multiple_value: Decimal | None = None,
    reported_inputs: dict[str, Any] | None = None,
    derived_metrics: dict[str, Any] | None = None,
    assumptions: dict[str, Any] | None = None,
    outputs: dict[str, Any] | None = None,
    sensitivity: list[dict[str, Any]] | None = None,
    missing_inputs: list[str] | None = None,
    warnings: list[str] | None = None,
    limitations: list[str] | None = None,
    validation_refs: dict[str, Any] | None = None,
    explanation: str | None = None,
    created_by: str = "system",
) -> ValuationRun:
    assump = assumptions or {}
    run = ValuationRun(
        company_id=company_id,
        security_id=security_id,
        financial_period_id=financial_period_id,
        template_assignment_id=template_assignment_id,
        template_id=template_id,
        template_revision=template_revision,
        suitability_tier=suitability_tier,
        method_id=method_id,
        formula_version=FORMULA_VERSION,
        valuation_date=valuation_date,
        price_date=price_date,
        period_end=period_end,
        published_at=published_at,
        adjustment_policy=adjustment_policy,
        currency=currency,
        status=status,
        enterprise_value=enterprise_value,
        equity_value=equity_value,
        intrinsic_value_per_share=intrinsic_value_per_share,
        multiple_value=multiple_value,
        reported_inputs_json=reported_inputs or {},
        derived_metrics_json=derived_metrics or {},
        assumptions_json=assump,
        assumption_hash=_hash_assumptions(assump),
        outputs_json=outputs or {},
        sensitivity_json=sensitivity,
        missing_inputs_json=missing_inputs or [],
        warnings_json=warnings or [],
        limitations_json=limitations or [],
        validation_refs_json=validation_refs or {},
        explanation=explanation,
        created_by=created_by,
        calculated_at=datetime.now(UTC),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _select_period(
    db: Session,
    company_id: UUID,
    payload: ValuationCalculateRequest,
) -> tuple[FinancialPeriod | None, str | None]:
    """Select an eligible financial period respecting anti-look-ahead publication rules."""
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
        if period.published_at is not None and period.published_at.date() > payload.valuation_date:
            raise ValidationDomainError(
                f"Financial period {period.id} published_at ({period.published_at.date()}) "
                f"is after valuation_date ({payload.valuation_date})."
            )
        if period.published_at is None and period.period_end > payload.valuation_date:
            raise ValidationDomainError(
                f"Financial period {period.id} period_end ({period.period_end}) "
                f"is after valuation_date ({payload.valuation_date})."
            )
        if payload.method_id == "pe" and period.reporting_frequency != "annual":
            return None, "P/E requires an annual reporting period; quarterly EPS is not used."
        return period, None

    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.company_id == company_id)
    )
    if payload.reporting_basis is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == payload.reporting_basis)
    if payload.method_id == "pe":
        stmt = stmt.where(FinancialPeriod.reporting_frequency == "annual")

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
    eligible: list[FinancialPeriod] = []
    for p in candidates:
        if p.published_at is not None:
            if p.published_at.date() <= payload.valuation_date:
                eligible.append(p)
        elif p.period_end <= payload.valuation_date:
            eligible.append(p)

    if not eligible:
        return None, "No eligible financial period published on or before valuation_date."
    if payload.reporting_basis is None:
        for p in eligible:
            if p.reporting_basis == "consolidated":
                return p, None
    return eligible[0], None


def _evaluate_t10_gates(
    db: Session,
    period: FinancialPeriod,
    method_id: str,
) -> tuple[str | None, list[str], dict[str, Any], list[str], str | None]:
    """Evaluate T10 validation completeness and blocking rules for a period and method."""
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
    required_rules = _METHOD_BLOCKERS[method_id]
    blockers = set(required_rules)
    evaluated_rule_ids = {val.rule_id for val in validations}
    missing_rules = [r for r in required_rules if r not in evaluated_rule_ids]

    failed_blockers: list[str] = []
    warnings: list[str] = []
    refs: dict[str, Any] = {
        "period_id": str(period.id),
        "required_rules": list(required_rules),
        "missing_required_rules": missing_rules,
        "rules": [],
    }

    for val in validations:
        refs["rules"].append(
            {
                "rule_id": val.rule_id,
                "status": val.status,
                "severity": val.severity,
            }
        )
        if val.status == "failed":
            if val.severity == "error" and val.rule_id in blockers:
                failed_blockers.append(f"{val.rule_id}: {val.explanation}")
            elif val.rule_id in _WARNING_RULES or val.severity == "warning":
                warnings.append(f"{val.rule_id}: {val.explanation}")

    if period.published_at is None:
        warnings.append("unknown_publication_date")

    if failed_blockers:
        return "blocked_by_quality", warnings, refs, [], "; ".join(failed_blockers)
    if missing_rules:
        return (
            "insufficient_data",
            warnings,
            refs,
            [f"quality.{r}" for r in missing_rules],
            (
                "Incomplete T10 validation coverage; missing required rules: "
                f"{', '.join(missing_rules)}."
            ),
        )
    return None, warnings, refs, [], None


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
    if len(equities) == 1:
        return equities[0]
    return None


def _compute_observed_session_proxy_gap(
    db: Session,
    exchange: str,
    price_date: date,
    valuation_date: date,
) -> int:
    """Count observed-session proxy gap over (price_date, valuation_date] per ADR-0012 5.B."""
    if price_date >= valuation_date:
        return 0

    observed_dates = set(
        db.scalars(
            select(MarketObservation.trading_date)
            .join(Security, MarketObservation.security_id == Security.id)
            .where(
                Security.exchange == exchange,
                MarketObservation.trading_date > price_date,
                MarketObservation.trading_date <= valuation_date,
            )
            .distinct()
        ).all()
    )

    gap = 0
    cursor = price_date + timedelta(days=1)
    while cursor < valuation_date:
        if cursor in observed_dates or cursor.weekday() < 5:
            gap += 1
        cursor += timedelta(days=1)

    if valuation_date in observed_dates:
        gap += 1
    return gap


def _resolve_t08_split_bonus_factor(
    db: Session,
    security: Security,
    period_end: date,
    as_of_date: date,
) -> tuple[str, Decimal, str | None]:
    """Compute cumulative T08 verified split/bonus price factor in (period_end, as_of_date]."""
    actions = list(
        db.scalars(
            select(CorporateAction).where(
                CorporateAction.security_id == security.id,
                CorporateAction.action_type.in_(("SPLIT", "BONUS")),
                CorporateAction.ex_date > period_end,
                CorporateAction.ex_date <= as_of_date,
            )
        ).all()
    )
    cum_factor = _ONE
    for act in actions:
        if act.verification_status != "verified":
            return (
                "blocked_by_quality",
                _ONE,
                f"Unverified {act.action_type} corporate action on {act.ex_date} blocks alignment.",
            )
        if act.ratio_numerator is None or act.ratio_denominator is None:
            return (
                "blocked_by_quality",
                _ONE,
                f"Incomplete {act.action_type} ratio on {act.ex_date}.",
            )
        cum_factor *= act.ratio_denominator / act.ratio_numerator
    return "ok", cum_factor, None


def _resolve_aligned_closing_shares(
    db: Session,
    company_id: UUID,
    security_id: UUID | None,
    period: FinancialPeriod,
    valuation_date: date,
    raw_shares: Decimal | None,
) -> tuple[str, UUID | None, Decimal | None, Decimal, list[str], list[str], str | None]:
    """Align closing_diluted_shares to valuation_date using T08 split/bonus factors."""
    security = _resolve_security(db, company_id, security_id)
    if raw_shares is None or raw_shares <= _ZERO:
        return (
            "ok",
            security.id if security else None,
            None,
            _ONE,
            ["balance_sheet.closing_diluted_shares"],
            ["missing_closing_diluted_shares"],
            None,
        )
    if security is None:
        return (
            "ok",
            None,
            None,
            _ONE,
            ["security_id"],
            ["unverified_share_basis_alignment"],
            None,
        )
    ca_status, cum_factor, ca_err = _resolve_t08_split_bonus_factor(
        db, security, period.period_end, valuation_date
    )
    if ca_status != "ok":
        return ca_status, security.id, None, _ONE, [], [], ca_err
    return "ok", security.id, raw_shares / cum_factor, cum_factor, [], [], None


def _resolve_market_price_and_split_factor(
    db: Session,
    security: Security,
    period: FinancialPeriod,
    valuation_date: date,
) -> tuple[str, MarketObservation | None, Decimal, int | None, list[str], str | None]:
    """Load latest EOD unadjusted close <= valuation_date and T08 split/bonus factor."""
    obs_rows = list(
        db.execute(
            select(MarketObservation, DataSource, SourceRetrieval)
            .join(DataSource, MarketObservation.data_source_id == DataSource.id)
            .join(SourceRetrieval, MarketObservation.retrieval_id == SourceRetrieval.id)
            .where(
                MarketObservation.security_id == security.id,
                MarketObservation.adjustment_policy == "unadjusted",
                MarketObservation.trading_date <= valuation_date,
            )
            .order_by(MarketObservation.trading_date.desc())
        ).all()
    )
    if not obs_rows:
        return "insufficient_data", None, _ONE, None, [], "No EOD market price <= valuation_date."

    obs, source, retrieval = obs_rows[0]
    if source.licensing_status == "prohibited" or retrieval.retrieval_status == "failed":
        return (
            "blocked_by_quality",
            obs,
            _ONE,
            None,
            [],
            "Market price source is prohibited or retrieval failed.",
        )
    if obs.currency != period.currency:
        return (
            "not_calculable",
            obs,
            _ONE,
            None,
            [],
            f"Market price currency ({obs.currency}) != period currency ({period.currency}).",
        )

    gap = _compute_observed_session_proxy_gap(
        db, security.exchange, obs.trading_date, valuation_date
    )
    warnings: list[str] = []
    if gap > 5:
        return (
            "insufficient_data",
            obs,
            _ONE,
            gap,
            warnings,
            f"Stale market price: observed_session_proxy_gap={gap} (> 5).",
        )
    if gap >= 3:
        warnings.append("stale_market_price")

    ca_status, cum_factor, ca_err = _resolve_t08_split_bonus_factor(
        db, security, period.period_end, obs.trading_date
    )
    if ca_status != "ok":
        return ca_status, obs, _ONE, gap, warnings, ca_err

    return "ok", obs, cum_factor, gap, warnings, None


def _item_val(
    items: dict[tuple[str, str], FinancialLineItem],
    stmt: str,
    key: str,
) -> Decimal | None:
    item = items.get((stmt, key))
    if item is None or item.reported_value is None:
        return None
    return item.reported_value


def _resolve_wacc(
    assump: dict[str, Any],
) -> tuple[str, Decimal | None, dict[str, Any], list[str], str | None]:
    """Validate exclusive WACC input methods per ADR-0012."""
    has_direct = "wacc" in assump and assump["wacc"] is not None
    comp_keys = ("equity_weight", "debt_weight", "cost_of_equity", "pre_tax_cost_of_debt")
    present_comp = [k for k in comp_keys if k in assump and assump[k] is not None]

    if has_direct and present_comp:
        return (
            "not_calculable",
            None,
            {},
            [],
            "Supply either direct 'wacc' or component-derived WACC inputs, never both.",
        )
    if not has_direct and not present_comp:
        return (
            "insufficient_data",
            None,
            {},
            ["assumptions.wacc_or_components"],
            "WACC (direct or component-derived) must be explicitly supplied.",
        )

    if has_direct:
        wacc = _to_decimal(assump["wacc"], "wacc")
        if wacc <= _ZERO:
            return "not_calculable", None, {}, [], "Direct 'wacc' must be positive."
        return "ok", wacc, {"wacc": str(wacc), "wacc_method": "direct"}, [], None

    missing_comp = [f"assumptions.{k}" for k in comp_keys if k not in present_comp]
    if "tax_rate" not in assump or assump["tax_rate"] is None:
        missing_comp.append("assumptions.tax_rate")
    if missing_comp:
        return (
            "insufficient_data",
            None,
            {},
            missing_comp,
            "Incomplete component-derived WACC inputs.",
        )

    w_e = _to_decimal(assump["equity_weight"], "equity_weight")
    w_d = _to_decimal(assump["debt_weight"], "debt_weight")
    k_e = _to_decimal(assump["cost_of_equity"], "cost_of_equity")
    k_d = _to_decimal(assump["pre_tax_cost_of_debt"], "pre_tax_cost_of_debt")
    tax = _to_decimal(assump["tax_rate"], "tax_rate")

    if w_e < _ZERO or w_d < _ZERO or abs((w_e + w_d) - _ONE) > _WEIGHT_TOL:
        return (
            "not_calculable",
            None,
            {},
            [],
            "WACC weights must be non-negative and sum to 1 within 0.0001.",
        )
    if k_e <= _ZERO or k_d <= _ZERO:
        return (
            "not_calculable",
            None,
            {},
            [],
            "cost_of_equity and pre_tax_cost_of_debt must be positive.",
        )
    if tax < _ZERO or tax > _MAX_TAX:
        return "not_calculable", None, {}, [], "tax_rate must be in [0, 0.60]."

    wacc = w_e * k_e + w_d * k_d * (_ONE - tax)
    return "ok", wacc, {"wacc": str(wacc), "wacc_method": "component_derived"}, [], None


def _resolve_terminal_reinvestment(
    g_inf: Decimal,
    b_n_input: Decimal | None,
    term_roic: Decimal | None,
) -> tuple[str, Decimal | None, Decimal | None, list[str], str | None]:
    """Apply deterministic Year-N transition-to-terminal reinvestment rules."""
    if term_roic is not None and term_roic <= _ZERO:
        return (
            "not_calculable",
            None,
            None,
            [],
            "terminal_roic must be strictly positive (even when terminal_growth_rate = 0).",
        )
    if b_n_input is None and term_roic is None:
        return (
            "insufficient_data",
            None,
            None,
            [],
            "Either reinvestment_rates[N-1] or terminal_roic must be supplied.",
        )

    def _check_sign_and_range(b_val: Decimal) -> str | None:
        if b_val >= _ONE:
            return "Terminal reinvestment_rate >= 1.0 produces non-positive terminal FCFF."
        if g_inf > _ZERO and b_val <= _ZERO:
            return "Positive terminal_growth_rate requires terminal_reinvestment_rate > 0."
        if g_inf == _ZERO and b_val != _ZERO:
            return "Zero terminal_growth_rate requires terminal_reinvestment_rate = 0."
        if g_inf < _ZERO and b_val >= _ZERO:
            return "Negative terminal_growth_rate requires terminal_reinvestment_rate < 0."
        return None

    if term_roic is not None and b_n_input is not None:
        if abs(g_inf - (b_n_input * term_roic)) > _ROIC_TOL:
            return (
                "not_calculable",
                None,
                None,
                [],
                "terminal_growth_rate != reinvestment_rates[N-1] * terminal_roic within 0.001.",
            )
        err = _check_sign_and_range(b_n_input)
        if err:
            return "not_calculable", None, None, [], err
        return "ok", b_n_input, term_roic, [], None

    if term_roic is not None:
        derived_b = g_inf / term_roic
        err = _check_sign_and_range(derived_b)
        if err:
            return "not_calculable", None, None, [], err
        return "ok", derived_b, term_roic, [], None

    # Only b_n_input supplied
    assert b_n_input is not None
    if b_n_input >= _ONE:
        return (
            "not_calculable",
            None,
            None,
            [],
            "Terminal reinvestment_rate >= 1.0 produces non-positive terminal FCFF.",
        )
    if b_n_input == _ZERO:
        if g_inf != _ZERO:
            return (
                "not_calculable",
                None,
                None,
                [],
                "Non-zero terminal_growth_rate with zero reinvestment implies invalid ROIC.",
            )
        return "ok", _ZERO, None, ["unverified_terminal_reinvestment"], None

    implied_roic = g_inf / b_n_input
    if implied_roic <= _ZERO:
        return (
            "not_calculable",
            None,
            None,
            [],
            "Supplied terminal_growth_rate and reinvestment_rates[N-1] imply ROIC <= 0.",
        )
    return "ok", b_n_input, implied_roic, ["unverified_terminal_reinvestment"], None


def _run_fcff_dcf(
    period: FinancialPeriod,
    items: dict[tuple[str, str], FinancialLineItem],
    assump: dict[str, Any],
    base_warnings: list[str],
    limitations: list[str],
    validation_refs: dict[str, Any],
    *,
    db: Session,
    company_id: UUID,
    security_id: UUID | None,
    template_assignment_id: UUID | None,
    template_id: str,
    template_revision: str,
    suitability_tier: str,
    valuation_date: date,
    created_by: str,
) -> ValuationRun:
    req_items = (
        ("income_statement", "revenue_from_operations"),
        ("income_statement", "ebit"),
        ("balance_sheet", "total_debt"),
        ("balance_sheet", "cash_and_equivalents"),
    )
    missing = [f"{s}.{k}" for s, k in req_items if _item_val(items, s, k) is None]
    if missing:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="insufficient_data",
            assumptions=assump,
            missing_inputs=missing,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Missing required historical financial inputs for FCFF DCF.",
            created_by=created_by,
        )

    rev_0 = _item_val(items, "income_statement", "revenue_from_operations")
    debt = _item_val(items, "balance_sheet", "total_debt")
    cash = _item_val(items, "balance_sheet", "cash_and_equivalents")
    raw_shares = _item_val(items, "balance_sheet", "closing_diluted_shares")
    assert rev_0 is not None and debt is not None and cash is not None
    net_debt = debt - cash

    sh_status, resolved_sec_id, shares_aligned, cum_factor, sh_missing, sh_warn, sh_err = (
        _resolve_aligned_closing_shares(
            db, company_id, security_id, period, valuation_date, raw_shares
        )
    )
    if sh_status != "ok":
        return _persist_run(
            db,
            company_id=company_id,
            security_id=resolved_sec_id,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status=sh_status,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=sh_err,
            created_by=created_by,
        )

    reported_inputs = {
        "revenue_from_operations": str(rev_0),
        "ebit": str(_item_val(items, "income_statement", "ebit")),
        "total_debt": str(debt),
        "cash_and_equivalents": str(cash),
        "closing_diluted_shares": str(raw_shares) if raw_shares is not None else None,
        "currency": period.currency,
    }

    req_assump = (
        "forecast_years",
        "revenue_growth_rates",
        "ebit_margins",
        "tax_rate",
        "reinvestment_rates",
        "terminal_growth_rate",
    )
    missing_assump = [f"assumptions.{k}" for k in req_assump if k not in assump]
    wacc_status, wacc, wacc_derived, wacc_missing, wacc_err = _resolve_wacc(assump)
    if missing_assump or wacc_status == "insufficient_data":
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="insufficient_data",
            reported_inputs=reported_inputs,
            assumptions=assump,
            missing_inputs=[*missing_assump, *wacc_missing],
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=wacc_err or "Missing required DCF assumptions.",
            created_by=created_by,
        )
    if wacc_status == "not_calculable" or wacc is None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="not_calculable",
            reported_inputs=reported_inputs,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=wacc_err,
            created_by=created_by,
        )

    n_years = assump["forecast_years"]
    if not isinstance(n_years, int) or isinstance(n_years, bool) or n_years < 3 or n_years > 10:
        raise ValidationDomainError("forecast_years must be an integer between 3 and 10.")

    conv = assump.get("discounting_convention", "end_of_year")
    if conv not in ("end_of_year", "mid_year"):
        raise ValidationDomainError("discounting_convention must be 'end_of_year' or 'mid_year'.")

    rev_rates = [_to_decimal(x, "revenue_growth_rates") for x in assump["revenue_growth_rates"]]
    margins = [_to_decimal(x, "ebit_margins") for x in assump["ebit_margins"]]
    reinv_raw = assump["reinvestment_rates"]
    if len(rev_rates) != n_years or len(margins) != n_years or len(reinv_raw) not in (
        n_years - 1,
        n_years,
    ):
        raise ValidationDomainError(
            "Array assumption lengths must match forecast_years (reinvestment_rates N-1 or N)."
        )

    tax_rate = _to_decimal(assump["tax_rate"], "tax_rate")
    if tax_rate < _ZERO or tax_rate > _MAX_TAX:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="not_calculable",
            reported_inputs=reported_inputs,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="tax_rate must be in [0, 0.60].",
            created_by=created_by,
        )

    g_inf = _to_decimal(assump["terminal_growth_rate"], "terminal_growth_rate")
    if any(g <= Decimal("-1") for g in rev_rates) or g_inf <= Decimal("-1") or g_inf >= wacc:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="not_calculable",
            reported_inputs=reported_inputs,
            derived_metrics=wacc_derived,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Growth rates must satisfy > -1 and terminal_growth_rate < wacc.",
            created_by=created_by,
        )

    explicit_b = [_to_decimal(x, "reinvestment_rates") for x in reinv_raw[: n_years - 1]]
    b_n_in = (
        _to_decimal(reinv_raw[n_years - 1], "reinvestment_rates[N-1]")
        if len(reinv_raw) == n_years and reinv_raw[n_years - 1] is not None
        else None
    )
    term_roic_in = (
        _to_decimal(assump["terminal_roic"], "terminal_roic")
        if assump.get("terminal_roic") is not None
        else None
    )

    tr_status, b_n_resolved, roic_resolved, tr_warnings, tr_err = _resolve_terminal_reinvestment(
        g_inf, b_n_in, term_roic_in
    )
    if tr_status != "ok" or b_n_resolved is None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="fcff_dcf",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status=tr_status,
            reported_inputs=reported_inputs,
            derived_metrics=wacc_derived,
            assumptions=assump,
            missing_inputs=["assumptions.terminal_roic_or_reinvestment"]
            if tr_status == "insufficient_data"
            else [],
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=tr_err,
            created_by=created_by,
        )

    warnings = [*base_warnings, *tr_warnings]
    if any(b < _ZERO for b in explicit_b):
        warnings.append("negative_reinvestment_warning")

    # Compute explicit years 1..N-1 (invariant across sensitivity scenarios)
    rev = rev_0
    nopats: list[Decimal] = []
    for t_idx in range(n_years):
        rev = rev * (_ONE + rev_rates[t_idx])
        ebit_t = rev * margins[t_idx]
        nopat_t = ebit_t * (_ONE - tax_rate) if ebit_t > _ZERO else ebit_t
        if nopat_t <= _ZERO:
            return _persist_run(
                db,
                company_id=company_id,
                security_id=None,
                financial_period_id=period.id,
                template_assignment_id=template_assignment_id,
                template_id=template_id,
                template_revision=template_revision,
                suitability_tier=suitability_tier,
                method_id="fcff_dcf",
                valuation_date=valuation_date,
                period_end=period.period_end,
                published_at=period.published_at,
                currency=period.currency,
                status="not_calculable",
                reported_inputs=reported_inputs,
                derived_metrics=wacc_derived,
                assumptions=assump,
                warnings=warnings,
                limitations=limitations,
                validation_refs=validation_refs,
                explanation=f"Forecast year {t_idx + 1} NOPAT <= 0; reinvestment_rate invalid.",
                created_by=created_by,
            )
        nopats.append(nopat_t)

    def _evaluate_case(
        case_wacc: Decimal,
        case_g: Decimal,
        case_b_n: Decimal,
    ) -> tuple[Decimal, Decimal, Decimal | None]:
        offset = _HALF if conv == "mid_year" else _ZERO
        pv_sum = _ZERO
        for t_idx in range(n_years - 1):
            fcff_t = nopats[t_idx] * (_ONE - explicit_b[t_idx])
            exp_t = Decimal(t_idx + 1) - offset
            pv_sum += fcff_t / ((_ONE + case_wacc) ** exp_t)

        fcff_n = nopats[n_years - 1] * (_ONE - case_b_n)
        exp_n = Decimal(n_years) - offset
        pv_fcff_n = fcff_n / ((_ONE + case_wacc) ** exp_n)
        tv_n = (fcff_n * (_ONE + case_g)) / (case_wacc - case_g)
        pv_tv = tv_n / ((_ONE + case_wacc) ** exp_n)
        ev_val = pv_sum + pv_fcff_n + pv_tv
        eq_val = ev_val - net_debt
        per_sh = (
            (eq_val / shares_aligned)
            if (shares_aligned is not None and shares_aligned > _ZERO)
            else None
        )
        return ev_val, eq_val, per_sh

    ev, eq, per_share = _evaluate_case(wacc, g_inf, b_n_resolved)
    missing_out: list[str] = list(sh_missing)
    warnings.extend(sh_warn)
    if ev < _ZERO:
        warnings.append("negative_enterprise_value")
    if eq < _ZERO:
        warnings.append("negative_equity_value")

    # 5x5 Sensitivity Grid preserving terminal consistency
    sensitivity: list[dict[str, Any]] = []
    for dw in _SENS_DELTAS:
        s_wacc = wacc + dw
        for dg in _SENS_DELTAS:
            s_g = g_inf + dg
            if s_wacc <= _ZERO or s_g <= Decimal("-1") or s_g >= s_wacc:
                sensitivity.append(
                    {
                        "wacc": str(s_wacc),
                        "terminal_growth_rate": str(s_g),
                        "scenario_terminal_reinvestment_rate": None,
                        "scenario_implied_terminal_roic": None,
                        "status": "not_calculable",
                        "enterprise_value": None,
                        "equity_value": None,
                        "intrinsic_value_per_share": None,
                        "warnings": [],
                        "reason": "Violates wacc > 0 or -1 < terminal_growth_rate < wacc.",
                    }
                )
                continue

            if term_roic_in is not None:
                s_stat, s_bn, s_roic, s_warn, s_err = _resolve_terminal_reinvestment(
                    s_g, None, term_roic_in
                )
            else:
                s_stat, s_bn, s_roic, s_warn, s_err = _resolve_terminal_reinvestment(
                    s_g, b_n_in, None
                )

            if s_stat != "ok" or s_bn is None:
                sensitivity.append(
                    {
                        "wacc": str(s_wacc),
                        "terminal_growth_rate": str(s_g),
                        "scenario_terminal_reinvestment_rate": None,
                        "scenario_implied_terminal_roic": None,
                        "status": "not_calculable",
                        "enterprise_value": None,
                        "equity_value": None,
                        "intrinsic_value_per_share": None,
                        "warnings": s_warn,
                        "reason": s_err,
                    }
                )
                continue

            s_ev, s_eq, s_ps = _evaluate_case(s_wacc, s_g, s_bn)
            sensitivity.append(
                {
                    "wacc": str(s_wacc),
                    "terminal_growth_rate": str(s_g),
                    "scenario_terminal_reinvestment_rate": str(s_bn),
                    "scenario_implied_terminal_roic": str(s_roic) if s_roic is not None else None,
                    "status": "calculated",
                    "enterprise_value": str(_q_val(s_ev)),
                    "equity_value": str(_q_val(s_eq)),
                    "intrinsic_value_per_share": str(_q_val(s_ps)) if s_ps is not None else None,
                    "warnings": s_warn,
                    "reason": None,
                }
            )

    derived = {
        **wacc_derived,
        "net_debt": str(net_debt),
        "resolved_year_n_reinvestment_rate": str(b_n_resolved),
        "implied_terminal_roic": str(roic_resolved) if roic_resolved is not None else None,
        "discounting_convention": conv,
        "cum_split_bonus_factor": str(cum_factor),
        "original_closing_diluted_shares": str(raw_shares) if raw_shares is not None else None,
        "closing_diluted_shares_aligned": (
            str(shares_aligned) if shares_aligned is not None else None
        ),
    }
    outputs = {
        "enterprise_value": str(_q_val(ev)),
        "equity_value": str(_q_val(eq)),
        "intrinsic_value_per_share": str(_q_val(per_share)) if per_share is not None else None,
    }
    return _persist_run(
        db,
        company_id=company_id,
        security_id=resolved_sec_id,
        financial_period_id=period.id,
        template_assignment_id=template_assignment_id,
        template_id=template_id,
        template_revision=template_revision,
        suitability_tier=suitability_tier,
        method_id="fcff_dcf",
        valuation_date=valuation_date,
        period_end=period.period_end,
        published_at=period.published_at,
        currency=period.currency,
        status="calculated",
        enterprise_value=_q_val(ev),
        equity_value=_q_val(eq),
        intrinsic_value_per_share=_q_val(per_share) if per_share is not None else None,
        reported_inputs=reported_inputs,
        derived_metrics=derived,
        assumptions=assump,
        outputs=outputs,
        sensitivity=sensitivity,
        missing_inputs=missing_out,
        warnings=warnings,
        limitations=limitations,
        validation_refs=validation_refs,
        created_by=created_by,
    )


def _run_residual_income(
    period: FinancialPeriod,
    items: dict[tuple[str, str], FinancialLineItem],
    assump: dict[str, Any],
    base_warnings: list[str],
    limitations: list[str],
    validation_refs: dict[str, Any],
    *,
    db: Session,
    company_id: UUID,
    security_id: UUID | None,
    template_assignment_id: UUID | None,
    template_id: str,
    template_revision: str,
    suitability_tier: str,
    valuation_date: date,
    created_by: str,
) -> ValuationRun:
    missing: list[str] = []
    b_0 = _item_val(items, "balance_sheet", "total_equity")
    if b_0 is None:
        missing.append("balance_sheet.total_equity")
    if template_id == "lender_nbfc":
        for stmt, key in _LENDER_ASSET_QUALITY_KEYS:
            if _item_val(items, stmt, key) is None:
                missing.append(f"{stmt}.{key}")
    if missing:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="residual_income",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="insufficient_data",
            assumptions=assump,
            missing_inputs=missing,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Missing required inputs (or lender asset-quality disclosures).",
            created_by=created_by,
        )

    assert b_0 is not None
    raw_shares = _item_val(items, "balance_sheet", "closing_diluted_shares")
    sh_status, resolved_sec_id, shares_aligned, cum_factor, sh_missing, sh_warn, sh_err = (
        _resolve_aligned_closing_shares(
            db, company_id, security_id, period, valuation_date, raw_shares
        )
    )
    if sh_status != "ok":
        return _persist_run(
            db,
            company_id=company_id,
            security_id=resolved_sec_id,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="residual_income",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status=sh_status,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=sh_err,
            created_by=created_by,
        )

    reported_inputs = {
        "total_equity": str(b_0),
        "closing_diluted_shares": str(raw_shares) if raw_shares is not None else None,
        "currency": period.currency,
    }

    req_assump = (
        "cost_of_equity",
        "forecast_years",
        "forecast_roes",
        "payout_ratios",
        "terminal_persistence",
    )
    missing_assump = [f"assumptions.{k}" for k in req_assump if k not in assump]
    if missing_assump:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="residual_income",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="insufficient_data",
            reported_inputs=reported_inputs,
            assumptions=assump,
            missing_inputs=missing_assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Missing required Residual Income assumptions.",
            created_by=created_by,
        )

    r_e = _to_decimal(assump["cost_of_equity"], "cost_of_equity")
    n_years = assump["forecast_years"]
    if not isinstance(n_years, int) or isinstance(n_years, bool) or n_years < 3 or n_years > 10:
        raise ValidationDomainError("forecast_years must be an integer between 3 and 10.")
    roes = [_to_decimal(x, "forecast_roes") for x in assump["forecast_roes"]]
    payouts = [_to_decimal(x, "payout_ratios") for x in assump["payout_ratios"]]
    omega = _to_decimal(assump["terminal_persistence"], "terminal_persistence")

    if len(roes) != n_years or len(payouts) != n_years:
        raise ValidationDomainError("forecast_roes and payout_ratios must match forecast_years.")
    if (
        b_0 <= _ZERO
        or r_e <= _ZERO
        or omega < _ZERO
        or omega >= _ONE
        or (_ONE + r_e - omega) <= _ZERO
        or any(p < _ZERO or p > _ONE for p in payouts)
    ):
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=template_assignment_id,
            template_id=template_id,
            template_revision=template_revision,
            suitability_tier=suitability_tier,
            method_id="residual_income",
            valuation_date=valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="not_calculable",
            reported_inputs=reported_inputs,
            assumptions=assump,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Invalid B_0 <= 0, cost_of_equity <= 0, payout_ratio, or persistence.",
            created_by=created_by,
        )

    b_curr = b_0
    pv_ri_sum = _ZERO
    last_ri = _ZERO
    for t_idx in range(n_years):
        ni_t = b_curr * roes[t_idx]
        eq_charge_t = b_curr * r_e
        ri_t = ni_t - eq_charge_t
        pv_ri_sum += ri_t / ((_ONE + r_e) ** (t_idx + 1))
        b_curr = b_curr + ni_t * (_ONE - payouts[t_idx])
        last_ri = ri_t

    tv_n = (last_ri * omega) / (_ONE + r_e - omega)
    pv_tv = tv_n / ((_ONE + r_e) ** n_years)
    eq_val = b_0 + pv_ri_sum + pv_tv
    per_share = (
        (eq_val / shares_aligned)
        if (shares_aligned is not None and shares_aligned > _ZERO)
        else None
    )

    warnings = [*base_warnings, *sh_warn]
    missing_out: list[str] = list(sh_missing)
    if eq_val < _ZERO:
        warnings.append("negative_equity_value")

    return _persist_run(
        db,
        company_id=company_id,
        security_id=resolved_sec_id,
        financial_period_id=period.id,
        template_assignment_id=template_assignment_id,
        template_id=template_id,
        template_revision=template_revision,
        suitability_tier=suitability_tier,
        method_id="residual_income",
        valuation_date=valuation_date,
        period_end=period.period_end,
        published_at=period.published_at,
        currency=period.currency,
        status="calculated",
        equity_value=_q_val(eq_val),
        intrinsic_value_per_share=_q_val(per_share) if per_share is not None else None,
        reported_inputs=reported_inputs,
        derived_metrics={
            "pv_residual_income_sum": str(_q_val(pv_ri_sum)),
            "pv_tv": str(_q_val(pv_tv)),
            "cum_split_bonus_factor": str(cum_factor),
            "original_closing_diluted_shares": (
                str(raw_shares) if raw_shares is not None else None
            ),
            "closing_diluted_shares_aligned": (
                str(shares_aligned) if shares_aligned is not None else None
            ),
        },
        assumptions=assump,
        outputs={
            "equity_value": str(_q_val(eq_val)),
            "intrinsic_value_per_share": str(_q_val(per_share)) if per_share is not None else None,
        },
        missing_inputs=missing_out,
        warnings=warnings,
        limitations=limitations,
        validation_refs=validation_refs,
        created_by=created_by,
    )


def calculate_valuation(
    db: Session, company_id: UUID, payload: ValuationCalculateRequest
) -> ValuationRun:
    """Execute a deterministic Stage-1 valuation and persist an append-only ValuationRun."""
    resolution = sector_template_service.resolve_company_template(
        db, company_id, as_of_date=payload.valuation_date
    )
    if resolution.status != "resolved" or resolution.template is None:
        raise ValidationDomainError(
            resolution.reason or f"Company {company_id} has an unresolved sector classification."
        )

    defn = resolution.template
    assignment_id = resolution.assignment.id if resolution.assignment else None
    method_spec = next(
        (m for m in defn.valuation_methods if m.method_id == payload.method_id),
        None,
    )
    if method_spec is None:
        raise ValidationDomainError(f"Method '{payload.method_id}' is not in template.")

    limitations = list(method_spec.limitations)
    if method_spec.suitability == "unsuitable":
        return _persist_run(
            db,
            company_id=company_id,
            security_id=payload.security_id,
            financial_period_id=payload.financial_period_id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id=payload.method_id,
            valuation_date=payload.valuation_date,
            status="unsuitable",
            assumptions=payload.assumptions,
            limitations=limitations,
            explanation=method_spec.rationale,
            created_by=payload.created_by,
        )

    period, period_err = _select_period(db, company_id, payload)
    if period is None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=payload.security_id,
            financial_period_id=None,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id=payload.method_id,
            valuation_date=payload.valuation_date,
            status="insufficient_data",
            assumptions=payload.assumptions,
            missing_inputs=["financial_period"],
            limitations=limitations,
            explanation=period_err,
            created_by=payload.created_by,
        )

    t10_status, base_warnings, validation_refs, t10_missing, t10_err = _evaluate_t10_gates(
        db, period, payload.method_id
    )
    if t10_status is not None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=payload.security_id,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id=payload.method_id,
            valuation_date=payload.valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status=t10_status,
            assumptions=payload.assumptions,
            missing_inputs=t10_missing,
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=t10_err,
            created_by=payload.created_by,
        )

    items = {(i.statement_type, i.metric_key): i for i in period.line_items}

    if payload.method_id == "fcff_dcf":
        return _run_fcff_dcf(
            period,
            items,
            payload.assumptions,
            base_warnings,
            limitations,
            validation_refs,
            db=db,
            company_id=company_id,
            security_id=payload.security_id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            valuation_date=payload.valuation_date,
            created_by=payload.created_by,
        )

    if payload.method_id == "residual_income":
        return _run_residual_income(
            period,
            items,
            payload.assumptions,
            base_warnings,
            limitations,
            validation_refs,
            db=db,
            company_id=company_id,
            security_id=payload.security_id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            valuation_date=payload.valuation_date,
            created_by=payload.created_by,
        )

    # Market-multiple methods (pe, pb)
    security = _resolve_security(db, company_id, payload.security_id)
    if security is None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=None,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id=payload.method_id,
            valuation_date=payload.valuation_date,
            period_end=period.period_end,
            published_at=period.published_at,
            currency=period.currency,
            status="insufficient_data",
            assumptions=payload.assumptions,
            missing_inputs=["security_id"],
            warnings=base_warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Specify security_id (no unique active EQUITY listing resolved).",
            created_by=payload.created_by,
        )

    p_status, obs, cum_factor, gap, p_warn, p_err = _resolve_market_price_and_split_factor(
        db, security, period, payload.valuation_date
    )
    if gap is not None:
        limitations = [
            *limitations,
            f"holiday_calendar_applied: false (observed_session_proxy_gap={gap})",
        ]
    if p_status != "ok" or obs is None:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=security.id,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id=payload.method_id,
            valuation_date=payload.valuation_date,
            price_date=obs.trading_date if obs else None,
            period_end=period.period_end,
            published_at=period.published_at,
            adjustment_policy="unadjusted",
            currency=period.currency,
            status=p_status,
            assumptions=payload.assumptions,
            missing_inputs=["market_observation"] if p_status == "insufficient_data" else [],
            warnings=[*base_warnings, *p_warn],
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=p_err,
            created_by=payload.created_by,
        )

    warnings = [*base_warnings, *p_warn]
    if payload.method_id == "pe":
        pat = _item_val(items, "income_statement", "profit_after_tax")
        wa_shares = _item_val(items, "income_statement", "weighted_average_diluted_shares")
        missing_pe = []
        if pat is None:
            missing_pe.append("income_statement.profit_after_tax")
        if wa_shares is None:
            missing_pe.append("income_statement.weighted_average_diluted_shares")
        if missing_pe or (wa_shares is not None and wa_shares <= _ZERO):
            return _persist_run(
                db,
                company_id=company_id,
                security_id=security.id,
                financial_period_id=period.id,
                template_assignment_id=assignment_id,
                template_id=defn.template_id,
                template_revision=defn.revision,
                suitability_tier=method_spec.suitability,
                method_id="pe",
                valuation_date=payload.valuation_date,
                price_date=obs.trading_date,
                period_end=period.period_end,
                published_at=period.published_at,
                adjustment_policy="unadjusted",
                currency=period.currency,
                status="insufficient_data" if missing_pe else "not_calculable",
                assumptions=payload.assumptions,
                missing_inputs=missing_pe,
                warnings=warnings,
                limitations=limitations,
                validation_refs=validation_refs,
                explanation=(
                    "Missing P/E inputs."
                    if missing_pe
                    else "weighted_average_diluted_shares <= 0; P/E is not calculable."
                ),
                created_by=payload.created_by,
            )

        assert pat is not None and wa_shares is not None
        eps_period = pat / wa_shares
        eps_aligned = eps_period * cum_factor
        if eps_aligned <= _ZERO:
            return _persist_run(
                db,
                company_id=company_id,
                security_id=security.id,
                financial_period_id=period.id,
                template_assignment_id=assignment_id,
                template_id=defn.template_id,
                template_revision=defn.revision,
                suitability_tier=method_spec.suitability,
                method_id="pe",
                valuation_date=payload.valuation_date,
                price_date=obs.trading_date,
                period_end=period.period_end,
                published_at=period.published_at,
                adjustment_policy="unadjusted",
                currency=period.currency,
                status="not_calculable",
                reported_inputs={"close": str(obs.close), "profit_after_tax": str(pat)},
                derived_metrics={"eps_aligned": str(_q_mult(eps_aligned))},
                assumptions=payload.assumptions,
                warnings=warnings,
                limitations=limitations,
                validation_refs=validation_refs,
                explanation="Diluted EPS <= 0; P/E is not calculable.",
                created_by=payload.created_by,
            )

        pe_val = _q_mult(obs.close / eps_aligned)
        return _persist_run(
            db,
            company_id=company_id,
            security_id=security.id,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id="pe",
            valuation_date=payload.valuation_date,
            price_date=obs.trading_date,
            period_end=period.period_end,
            published_at=period.published_at,
            adjustment_policy="unadjusted",
            currency=period.currency,
            status="calculated",
            multiple_value=pe_val,
            reported_inputs={
                "close": str(obs.close),
                "profit_after_tax": str(pat),
                "weighted_average_diluted_shares": str(wa_shares),
            },
            derived_metrics={
                "cum_split_bonus_factor": str(cum_factor),
                "eps_aligned": str(_q_mult(eps_aligned)),
                "observed_session_proxy_gap": gap,
            },
            assumptions=payload.assumptions,
            outputs={"pe_multiple": str(pe_val)},
            warnings=warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            created_by=payload.created_by,
        )

    # P/B
    total_equity = _item_val(items, "balance_sheet", "total_equity")
    close_shares = _item_val(items, "balance_sheet", "closing_diluted_shares")
    missing_pb: list[str] = []
    if total_equity is None:
        missing_pb.append("balance_sheet.total_equity")
    if close_shares is None:
        missing_pb.append("balance_sheet.closing_diluted_shares")
    if defn.template_id == "lender_nbfc":
        for stmt, key in _LENDER_ASSET_QUALITY_KEYS:
            if _item_val(items, stmt, key) is None:
                missing_pb.append(f"{stmt}.{key}")
    if missing_pb:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=security.id,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id="pb",
            valuation_date=payload.valuation_date,
            price_date=obs.trading_date,
            period_end=period.period_end,
            published_at=period.published_at,
            adjustment_policy="unadjusted",
            currency=period.currency,
            status="insufficient_data",
            assumptions=payload.assumptions,
            missing_inputs=missing_pb,
            warnings=warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation=(
                "Missing required inputs for P/B (closing_diluted_shares / lender NPA-CRAR)."
            ),
            created_by=payload.created_by,
        )

    assert total_equity is not None and close_shares is not None
    if total_equity <= _ZERO or close_shares <= _ZERO:
        return _persist_run(
            db,
            company_id=company_id,
            security_id=security.id,
            financial_period_id=period.id,
            template_assignment_id=assignment_id,
            template_id=defn.template_id,
            template_revision=defn.revision,
            suitability_tier=method_spec.suitability,
            method_id="pb",
            valuation_date=payload.valuation_date,
            price_date=obs.trading_date,
            period_end=period.period_end,
            published_at=period.published_at,
            adjustment_policy="unadjusted",
            currency=period.currency,
            status="not_calculable",
            reported_inputs={"close": str(obs.close), "total_equity": str(total_equity)},
            assumptions=payload.assumptions,
            warnings=warnings,
            limitations=limitations,
            validation_refs=validation_refs,
            explanation="Total equity or closing_diluted_shares <= 0; P/B not calculable.",
            created_by=payload.created_by,
        )

    shares_aligned = close_shares / cum_factor
    bvps_aligned = total_equity / shares_aligned
    if bvps_aligned < _ONE:
        warnings.append("near_zero_book_value")
    pb_val = _q_mult(obs.close / bvps_aligned)

    return _persist_run(
        db,
        company_id=company_id,
        security_id=security.id,
        financial_period_id=period.id,
        template_assignment_id=assignment_id,
        template_id=defn.template_id,
        template_revision=defn.revision,
        suitability_tier=method_spec.suitability,
        method_id="pb",
        valuation_date=payload.valuation_date,
        price_date=obs.trading_date,
        period_end=period.period_end,
        published_at=period.published_at,
        adjustment_policy="unadjusted",
        currency=period.currency,
        status="calculated",
        multiple_value=pb_val,
        reported_inputs={
            "close": str(obs.close),
            "total_equity": str(total_equity),
            "closing_diluted_shares": str(close_shares),
        },
        derived_metrics={
            "cum_split_bonus_factor": str(cum_factor),
            "shares_aligned": str(shares_aligned),
            "bvps_aligned": str(_q_val(bvps_aligned)),
            "observed_session_proxy_gap": gap,
        },
        assumptions=payload.assumptions,
        outputs={"pb_multiple": str(pb_val)},
        warnings=warnings,
        limitations=limitations,
        validation_refs=validation_refs,
        created_by=payload.created_by,
    )


def get_valuation_run(db: Session, valuation_id: UUID) -> ValuationRun:
    """Return a single persisted ValuationRun or raise NotFoundError."""
    run = db.get(ValuationRun, valuation_id)
    if run is None:
        raise NotFoundError(f"Valuation run {valuation_id} not found.")
    return run


def list_company_valuation_history(
    db: Session,
    company_id: UUID,
    *,
    method_id: str | None = None,
    status_filter: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[ValuationRun]:
    """Retrieve append-only historical valuation runs for a company."""
    stmt = select(ValuationRun).where(ValuationRun.company_id == company_id)
    if method_id is not None:
        stmt = stmt.where(ValuationRun.method_id == method_id)
    if status_filter is not None:
        stmt = stmt.where(ValuationRun.status == status_filter)
    if start_date is not None:
        stmt = stmt.where(ValuationRun.valuation_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(ValuationRun.valuation_date <= end_date)
    return list(
        db.scalars(
            stmt.order_by(ValuationRun.valuation_date.desc(), ValuationRun.calculated_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
