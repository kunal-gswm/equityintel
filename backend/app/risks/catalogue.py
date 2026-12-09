"""Centralized deterministic risk rule catalogue (`risk_register.v1`)."""

from dataclasses import dataclass

from app.quality import rules as quality_rules

RULE_SET_ID = "risk_register.v1"

_PROVENANCE_BLOCKERS = (
    quality_rules.PRV_RETRIEVAL_STATUS,
    quality_rules.PRV_LICENSING_STATUS,
)
_DOMAIN_BLOCKERS: dict[str, tuple[str, ...]] = {
    "income_statement": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_IS_TOTAL_INCOME,
        quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
    ),
    "balance_sheet": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
    ),
    "cash_flow": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_CF_NET_CHANGE,
    ),
    "mixed": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.FIN_IS_TOTAL_INCOME,
        quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
    ),
    "market": (),
    "governance": (
        *_PROVENANCE_BLOCKERS,
        quality_rules.PRV_PUBLICATION_DATE,
        quality_rules.FIN_IS_TOTAL_INCOME,
        quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
        quality_rules.FIN_BS_ACCOUNTING_IDENTITY,
        quality_rules.FIN_CF_NET_CHANGE,
    ),
    "analyst": (),
}


@dataclass(frozen=True)
class RiskRuleDefinition:
    """Declarative deterministic risk rule."""

    rule_id: str
    category: str
    title: str
    description: str
    sector_applicability: str  # "non_financial_operating_company" | "lender_nbfc" | "all"
    quality_domain: str
    monitoring_indicators: tuple[str, ...]
    trigger_conditions: str


RISK_CATALOGUE: tuple[RiskRuleDefinition, ...] = (
    RiskRuleDefinition(
        rule_id="RISK_FIN_HIGH_LEVERAGE",
        category="financial",
        title="Elevated Financial Leverage",
        description="Assesses balance-sheet debt burden relative to shareholders' equity.",
        sector_applicability="non_financial_operating_company",
        quality_domain="balance_sheet",
        monitoring_indicators=("debt_to_equity", "total_debt", "total_equity"),
        trigger_conditions="High if debt_to_equity > 2.0 or total_equity <= 0; Medium if > 1.0.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_FIN_LOW_INTEREST_COVERAGE",
        category="financial",
        title="Weak Interest Coverage",
        description="Assesses operating earnings buffer over period finance costs.",
        sector_applicability="non_financial_operating_company",
        quality_domain="income_statement",
        monitoring_indicators=("interest_coverage", "ebit", "finance_costs"),
        trigger_conditions="High if interest_coverage < 1.5; Medium if < 3.0.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_FIN_CASH_FLOW_WEAKNESS",
        category="financial",
        title="Operating & Free Cash Flow Weakness",
        description="Assesses operating cash generation and post-capex free cash flow.",
        sector_applicability="non_financial_operating_company",
        quality_domain="cash_flow",
        monitoring_indicators=("operating_cash_flow", "capital_expenditure", "free_cash_flow"),
        trigger_conditions="High if operating_cash_flow <= 0; Medium if free_cash_flow < 0.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_LIQ_WORKING_CAPITAL_PRESSURE",
        category="liquidity",
        title="Short-Term Liquidity & Working-Capital Pressure",
        description="Assesses short-term current-asset coverage of current liabilities.",
        sector_applicability="non_financial_operating_company",
        quality_domain="balance_sheet",
        monitoring_indicators=("current_ratio", "current_assets", "current_liabilities"),
        trigger_conditions="High if current_ratio < 1.0; Medium if < 1.25.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_BUS_REVENUE_AND_EARNINGS_DECLINE",
        category="business",
        title="Revenue and Earnings Contraction",
        description="Assesses historical top-line and bottom-line growth deterioration.",
        sector_applicability="non_financial_operating_company",
        quality_domain="income_statement",
        monitoring_indicators=("revenue_growth", "net_profit_growth"),
        trigger_conditions="High if both < 0%; Medium if either < -10%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_BUS_MARGIN_COMPRESSION",
        category="business",
        title="Operating Margin Weakness",
        description="Assesses operating profitability relative to revenue from operations.",
        sector_applicability="non_financial_operating_company",
        quality_domain="income_statement",
        monitoring_indicators=("operating_profit_margin", "ebit", "revenue_from_operations"),
        trigger_conditions="High if operating_profit_margin < 0%; Medium if < 5%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_CRD_ASSET_QUALITY_NPA",
        category="credit",
        title="Lender Asset-Quality & NPA Risk",
        description="Assesses gross and net non-performing asset ratios for lenders/NBFCs.",
        sector_applicability="lender_nbfc",
        quality_domain="balance_sheet",
        monitoring_indicators=("gross_npa", "net_npa"),
        trigger_conditions="High if gross_npa >= 5.0% or net_npa >= 2.0%; Medium if >= 2.5%/1.0%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_CRD_CAPITAL_ADEQUACY",
        category="credit",
        title="Regulatory Capital Adequacy Risk",
        description="Assesses capital adequacy ratio (CRAR) buffer for lenders/NBFCs.",
        sector_applicability="lender_nbfc",
        quality_domain="balance_sheet",
        monitoring_indicators=("capital_adequacy_ratio",),
        trigger_conditions="High if capital_adequacy_ratio < 12.0%; Medium if < 15.0%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_CRD_PROVISION_COVERAGE",
        category="credit",
        title="Provision Coverage Adequacy Risk",
        description="Assesses loan-loss provision coverage ratio against stressed assets.",
        sector_applicability="lender_nbfc",
        quality_domain="balance_sheet",
        monitoring_indicators=("provision_coverage_ratio",),
        trigger_conditions="High if provision_coverage_ratio < 50.0%; Medium if < 70.0%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_LIQ_LENDER_FUNDING_AND_ROA",
        category="liquidity",
        title="Lender Return on Assets & Funding Risk",
        description="Assesses lender ROA and deposit/loan-book growth where disclosed.",
        sector_applicability="lender_nbfc",
        quality_domain="mixed",
        monitoring_indicators=("roa", "deposit_growth", "loan_book_growth"),
        trigger_conditions="High if roa < 0.5%; Medium if < 1.0%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_MKT_DRAWDOWN_AND_VOLATILITY",
        category="market",
        title="Market Price Drawdown & Volatility",
        description="Assesses trailing peak-to-trough drawdown using EOD market observations.",
        sector_applicability="all",
        quality_domain="market",
        monitoring_indicators=("max_drawdown_pct", "atr"),
        trigger_conditions="High if max_drawdown >= 30%; Medium if >= 15%.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_GOV_DISCLOSURE_AND_QUALITY",
        category="governance",
        title="Financial Disclosure, Provenance & Quality Risk",
        description="Assesses T10 validation failures, unknown publication dates, and licensing.",
        sector_applicability="all",
        quality_domain="governance",
        monitoring_indicators=("fin_quality.v1", "published_at", "licensing_status"),
        trigger_conditions=(
            "High on T10 error failure or prohibited source; Medium on unknown/restricted "
            "licensing or missing publication date."
        ),
    ),
    RiskRuleDefinition(
        rule_id="RISK_GOV_CONCENTRATION_AND_RELATED_PARTY",
        category="governance",
        title="Governance, Concentration & Related-Party Risk",
        description="Captures explicit analyst-attested governance or related-party concerns.",
        sector_applicability="all",
        quality_domain="analyst",
        monitoring_indicators=("analyst_governance_findings",),
        trigger_conditions="Requires explicit analyst-attested evidence; missing if not supplied.",
    ),
    RiskRuleDefinition(
        rule_id="RISK_MAC_RATE_FX_COMMODITY",
        category="macro",
        title="Macro, Interest-Rate, FX & Commodity Exposure",
        description="Captures explicit analyst-attested macro sensitivities.",
        sector_applicability="all",
        quality_domain="analyst",
        monitoring_indicators=("analyst_macro_exposures",),
        trigger_conditions="Requires explicit analyst-attested exposure; missing if not supplied.",
    ),
)


def blocking_rules_for_domain(quality_domain: str) -> tuple[str, ...]:
    """Return T10 rule IDs that block a risk rule's underlying financial evidence."""
    return _DOMAIN_BLOCKERS[quality_domain]
