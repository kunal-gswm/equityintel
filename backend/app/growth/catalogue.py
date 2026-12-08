"""Centralized growth metric catalogue and comparison-period rules."""

from dataclasses import dataclass

from app.quality import rules as quality_rules

CATALOGUE_VERSION = "growth.v1"

_PROVENANCE_BLOCKERS = (
    quality_rules.PRV_RETRIEVAL_STATUS,
    quality_rules.PRV_LICENSING_STATUS,
)
_IS_BLOCKERS = (
    *_PROVENANCE_BLOCKERS,
    quality_rules.FIN_IS_TOTAL_INCOME,
    quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
)
_BS_BLOCKERS = (
    *_PROVENANCE_BLOCKERS,
    quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
)
_CF_BLOCKERS = (
    *_PROVENANCE_BLOCKERS,
    quality_rules.FIN_CF_NET_CHANGE,
)


@dataclass(frozen=True)
class GrowthMetricDefinition:
    """Declarative definition for a historical financial growth metric."""

    metric_id: str
    formula: str
    required_metrics: tuple[tuple[str, str], ...]
    blocking_rules: tuple[str, ...]
    applicable_frequencies: tuple[str, ...]


GROWTH_CATALOGUE: tuple[GrowthMetricDefinition, ...] = (
    GrowthMetricDefinition(
        metric_id="revenue_growth",
        formula="(curr_rev - prev_rev) / abs(prev_rev) * 100",
        required_metrics=(("income_statement", "revenue_from_operations"),),
        blocking_rules=_IS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="operating_profit_growth",
        formula="(curr_ebit - prev_ebit) / abs(prev_ebit) * 100",
        required_metrics=(("income_statement", "ebit"),),
        blocking_rules=_IS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="net_profit_growth",
        formula="(curr_pat - prev_pat) / abs(prev_pat) * 100",
        required_metrics=(("income_statement", "profit_after_tax"),),
        blocking_rules=_IS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="eps_growth",
        formula="(curr_eps - prev_eps) / abs(prev_eps) * 100",
        required_metrics=(("ratio_or_is", "eps"),),
        blocking_rules=_IS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="total_assets_growth",
        formula="(curr_assets - prev_assets) / abs(prev_assets) * 100",
        required_metrics=(("balance_sheet", "total_assets"),),
        blocking_rules=_BS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="total_equity_growth",
        formula="(curr_equity - prev_equity) / abs(prev_equity) * 100",
        required_metrics=(("balance_sheet", "total_equity"),),
        blocking_rules=_BS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="total_debt_growth",
        formula="(curr_debt - prev_debt) / abs(prev_debt) * 100",
        required_metrics=(("balance_sheet", "total_debt"),),
        blocking_rules=_BS_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="operating_cash_flow_growth",
        formula="(curr_cfo - prev_cfo) / abs(prev_cfo) * 100",
        required_metrics=(("cash_flow", "operating_cash_flow"),),
        blocking_rules=_CF_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
    GrowthMetricDefinition(
        metric_id="free_cash_flow_growth",
        formula="FCF = CFO - abs(capex); (curr_fcf - prev_fcf) / abs(prev_fcf) * 100",
        required_metrics=(
            ("cash_flow", "operating_cash_flow"),
            ("cash_flow", "capital_expenditure"),
        ),
        blocking_rules=_CF_BLOCKERS,
        applicable_frequencies=("quarterly", "half_yearly", "annual"),
    ),
)

GROWTH_TYPES_BY_FREQUENCY: dict[str, tuple[tuple[str, int, int], ...]] = {
    "quarterly": (
        ("qoq", 75, 110),
        ("yoy", 350, 380),
    ),
    "half_yearly": (
        ("hoh", 170, 195),
        ("yoy", 350, 380),
    ),
    "annual": (
        ("annual_yoy", 350, 380),
    ),
}
