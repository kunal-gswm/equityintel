"""Centralized fundamental ratio catalogue with canonical metric dependencies."""

from dataclasses import dataclass

from app.quality import rules as quality_rules

CATALOGUE_VERSION = "ratios.v1"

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
_MIXED_BLOCKERS = (
    *_PROVENANCE_BLOCKERS,
    quality_rules.FIN_IS_TOTAL_INCOME,
    quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
    quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
)


@dataclass(frozen=True)
class RatioDefinition:
    """Declarative definition for a deterministic fundamental ratio."""

    ratio_id: str
    category: str
    formula: str
    required_metrics: tuple[tuple[str, str], ...]
    unit: str
    default_method: str
    uses_average_balance: bool
    blocking_rules: tuple[str, ...]
    interpretation: str


RATIO_CATALOGUE: tuple[RatioDefinition, ...] = (
    RatioDefinition(
        ratio_id="gross_profit_margin",
        category="profitability",
        formula="gross_profit / revenue_from_operations",
        required_metrics=(
            ("income_statement", "gross_profit"),
            ("income_statement", "revenue_from_operations"),
        ),
        unit="ratio",
        default_method="flow",
        uses_average_balance=False,
        blocking_rules=_IS_BLOCKERS,
        interpretation="Gross profit per unit of operating revenue over the reporting period.",
    ),
    RatioDefinition(
        ratio_id="operating_profit_margin",
        category="profitability",
        formula="ebit / revenue_from_operations",
        required_metrics=(
            ("income_statement", "ebit"),
            ("income_statement", "revenue_from_operations"),
        ),
        unit="ratio",
        default_method="flow",
        uses_average_balance=False,
        blocking_rules=_IS_BLOCKERS,
        interpretation="Operating profit (EBIT) per unit of operating revenue.",
    ),
    RatioDefinition(
        ratio_id="net_profit_margin",
        category="profitability",
        formula="profit_after_tax / revenue_from_operations",
        required_metrics=(
            ("income_statement", "profit_after_tax"),
            ("income_statement", "revenue_from_operations"),
        ),
        unit="ratio",
        default_method="flow",
        uses_average_balance=False,
        blocking_rules=_IS_BLOCKERS,
        interpretation="Net profit after tax per unit of operating revenue.",
    ),
    RatioDefinition(
        ratio_id="roa",
        category="profitability",
        formula="profit_after_tax / total_assets",
        required_metrics=(
            ("income_statement", "profit_after_tax"),
            ("balance_sheet", "total_assets"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="Net profit relative to average or closing total assets.",
    ),
    RatioDefinition(
        ratio_id="roe",
        category="profitability",
        formula="profit_after_tax / total_equity",
        required_metrics=(
            ("income_statement", "profit_after_tax"),
            ("balance_sheet", "total_equity"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="Net profit relative to average or closing shareholders' equity.",
    ),
    RatioDefinition(
        ratio_id="roce",
        category="profitability",
        formula="ebit / (total_assets - current_liabilities)",
        required_metrics=(
            ("income_statement", "ebit"),
            ("balance_sheet", "total_assets"),
            ("balance_sheet", "current_liabilities"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="EBIT relative to average or closing capital employed.",
    ),
    RatioDefinition(
        ratio_id="current_ratio",
        category="liquidity",
        formula="current_assets / current_liabilities",
        required_metrics=(
            ("balance_sheet", "current_assets"),
            ("balance_sheet", "current_liabilities"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=False,
        blocking_rules=_BS_BLOCKERS,
        interpretation="Short-term liquidity coverage at period end.",
    ),
    RatioDefinition(
        ratio_id="quick_ratio",
        category="liquidity",
        formula="(current_assets - inventories) / current_liabilities",
        required_metrics=(
            ("balance_sheet", "current_assets"),
            ("balance_sheet", "inventories"),
            ("balance_sheet", "current_liabilities"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=False,
        blocking_rules=_BS_BLOCKERS,
        interpretation="Liquid current assets (excluding inventories) to current liabilities.",
    ),
    RatioDefinition(
        ratio_id="cash_ratio",
        category="liquidity",
        formula="cash_and_equivalents / current_liabilities",
        required_metrics=(
            ("balance_sheet", "cash_and_equivalents"),
            ("balance_sheet", "current_liabilities"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=False,
        blocking_rules=_BS_BLOCKERS,
        interpretation="Cash and cash equivalents relative to current liabilities.",
    ),
    RatioDefinition(
        ratio_id="debt_to_equity",
        category="leverage",
        formula="total_debt / total_equity",
        required_metrics=(
            ("balance_sheet", "total_debt"),
            ("balance_sheet", "total_equity"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=False,
        blocking_rules=_BS_BLOCKERS,
        interpretation="Total debt relative to shareholders' equity at period end.",
    ),
    RatioDefinition(
        ratio_id="debt_ratio",
        category="leverage",
        formula="total_debt / total_assets",
        required_metrics=(
            ("balance_sheet", "total_debt"),
            ("balance_sheet", "total_assets"),
        ),
        unit="ratio",
        default_method="point_in_time",
        uses_average_balance=False,
        blocking_rules=_BS_BLOCKERS,
        interpretation="Share of total assets financed by debt at period end.",
    ),
    RatioDefinition(
        ratio_id="interest_coverage",
        category="leverage",
        formula="ebit / finance_costs",
        required_metrics=(
            ("income_statement", "ebit"),
            ("income_statement", "finance_costs"),
        ),
        unit="multiple",
        default_method="flow",
        uses_average_balance=False,
        blocking_rules=_IS_BLOCKERS,
        interpretation="Operating earnings coverage of period finance costs.",
    ),
    RatioDefinition(
        ratio_id="asset_turnover",
        category="efficiency",
        formula="revenue_from_operations / total_assets",
        required_metrics=(
            ("income_statement", "revenue_from_operations"),
            ("balance_sheet", "total_assets"),
        ),
        unit="multiple",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="Operating revenue generated per unit of average or closing assets.",
    ),
    RatioDefinition(
        ratio_id="inventory_turnover",
        category="efficiency",
        formula="cost_of_goods_sold / inventories",
        required_metrics=(
            ("income_statement", "cost_of_goods_sold"),
            ("balance_sheet", "inventories"),
        ),
        unit="multiple",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="Cost of goods sold relative to average or closing inventories.",
    ),
    RatioDefinition(
        ratio_id="receivables_turnover",
        category="efficiency",
        formula="revenue_from_operations / trade_receivables",
        required_metrics=(
            ("income_statement", "revenue_from_operations"),
            ("balance_sheet", "trade_receivables"),
        ),
        unit="multiple",
        default_method="point_in_time",
        uses_average_balance=True,
        blocking_rules=_MIXED_BLOCKERS,
        interpretation="Operating revenue relative to average or closing trade receivables.",
    ),
    RatioDefinition(
        ratio_id="eps",
        category="per_share",
        formula="profit_after_tax / weighted_average_diluted_shares",
        required_metrics=(
            ("income_statement", "profit_after_tax"),
            ("income_statement", "weighted_average_diluted_shares"),
        ),
        unit="per_share",
        default_method="flow",
        uses_average_balance=False,
        blocking_rules=_IS_BLOCKERS,
        interpretation="Net profit attributable per weighted-average diluted share.",
    ),
)
