"""Centralized, deterministic sector template catalogue for T14."""

from dataclasses import dataclass
from datetime import date

from app.quality import rules as quality_rules

CATALOGUE_VERSION = "sector_templates.v1"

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
    "regulatory": _PROVENANCE_BLOCKERS,
}


@dataclass(frozen=True)
class TemplateMetricSpec:
    """Specification of a metric's canonical source and T10 quality domain."""

    metric_id: str
    label: str
    source_kind: str  # "line_item" | "ratio" | "growth" | "derived"
    required_line_items: tuple[tuple[str, str], ...]
    quality_domain: str
    notes: str | None = None


@dataclass(frozen=True)
class ValuationMethodSpec:
    """Suitability specification for a valuation methodology under a template."""

    method_id: str
    name: str
    suitability: str  # "primary" | "eligible" | "secondary" | "limited" | "unsuitable"
    rationale: str
    required_metrics: tuple[str, ...]
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class TemplateChangeEntry:
    """Recorded revision history entry for a sector template."""

    revision: str
    effective_date: date
    summary: str


@dataclass(frozen=True)
class SectorTemplateDefinition:
    """Complete deterministic definition for a sector template."""

    template_id: str
    name: str
    description: str
    definition_version: str
    revision: str
    effective_date: date
    applicable_classifications: tuple[str, ...]
    required_metrics: tuple[str, ...]
    optional_metrics: tuple[str, ...]
    inapplicable_metrics: tuple[str, ...]
    valuation_methods: tuple[ValuationMethodSpec, ...]
    required_input_data: tuple[str, ...]
    known_limitations: tuple[str, ...]
    change_history: tuple[TemplateChangeEntry, ...]
    supported_reporting_bases: tuple[str, ...] = ("consolidated", "standalone")
    preferred_reporting_basis: str = "consolidated"


METRIC_REGISTRY: dict[str, TemplateMetricSpec] = {
    "revenue_from_operations": TemplateMetricSpec(
        metric_id="revenue_from_operations",
        label="Revenue from Operations",
        source_kind="line_item",
        required_line_items=(("income_statement", "revenue_from_operations"),),
        quality_domain="income_statement",
    ),
    "revenue_growth": TemplateMetricSpec(
        metric_id="revenue_growth",
        label="Revenue Growth",
        source_kind="growth",
        required_line_items=(("income_statement", "revenue_from_operations"),),
        quality_domain="income_statement",
    ),
    "gross_profit": TemplateMetricSpec(
        metric_id="gross_profit",
        label="Gross Profit",
        source_kind="line_item",
        required_line_items=(("income_statement", "gross_profit"),),
        quality_domain="income_statement",
    ),
    "gross_profit_margin": TemplateMetricSpec(
        metric_id="gross_profit_margin",
        label="Gross Profit Margin",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "gross_profit"),
            ("income_statement", "revenue_from_operations"),
        ),
        quality_domain="income_statement",
    ),
    "ebitda": TemplateMetricSpec(
        metric_id="ebitda",
        label="EBITDA",
        source_kind="line_item",
        required_line_items=(("income_statement", "ebitda"),),
        quality_domain="income_statement",
    ),
    "ebitda_margin": TemplateMetricSpec(
        metric_id="ebitda_margin",
        label="EBITDA Margin",
        source_kind="derived",
        required_line_items=(
            ("income_statement", "ebitda"),
            ("income_statement", "revenue_from_operations"),
        ),
        quality_domain="income_statement",
    ),
    "ebit": TemplateMetricSpec(
        metric_id="ebit",
        label="EBIT (Operating Profit)",
        source_kind="line_item",
        required_line_items=(("income_statement", "ebit"),),
        quality_domain="income_statement",
    ),
    "operating_profit_margin": TemplateMetricSpec(
        metric_id="operating_profit_margin",
        label="Operating Profit Margin",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "ebit"),
            ("income_statement", "revenue_from_operations"),
        ),
        quality_domain="income_statement",
    ),
    "profit_after_tax": TemplateMetricSpec(
        metric_id="profit_after_tax",
        label="Profit After Tax (PAT)",
        source_kind="line_item",
        required_line_items=(("income_statement", "profit_after_tax"),),
        quality_domain="income_statement",
    ),
    "net_profit_margin": TemplateMetricSpec(
        metric_id="net_profit_margin",
        label="Net Profit Margin",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "profit_after_tax"),
            ("income_statement", "revenue_from_operations"),
        ),
        quality_domain="income_statement",
    ),
    "roe": TemplateMetricSpec(
        metric_id="roe",
        label="Return on Equity (ROE)",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "profit_after_tax"),
            ("balance_sheet", "total_equity"),
        ),
        quality_domain="mixed",
    ),
    "roa": TemplateMetricSpec(
        metric_id="roa",
        label="Return on Assets (ROA)",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "profit_after_tax"),
            ("balance_sheet", "total_assets"),
        ),
        quality_domain="mixed",
    ),
    "roce": TemplateMetricSpec(
        metric_id="roce",
        label="Return on Capital Employed (ROCE)",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "ebit"),
            ("balance_sheet", "total_assets"),
            ("balance_sheet", "current_liabilities"),
        ),
        quality_domain="mixed",
    ),
    "debt_to_equity": TemplateMetricSpec(
        metric_id="debt_to_equity",
        label="Debt to Equity",
        source_kind="ratio",
        required_line_items=(
            ("balance_sheet", "total_debt"),
            ("balance_sheet", "total_equity"),
        ),
        quality_domain="balance_sheet",
    ),
    "interest_coverage": TemplateMetricSpec(
        metric_id="interest_coverage",
        label="Interest Coverage",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "ebit"),
            ("income_statement", "finance_costs"),
        ),
        quality_domain="income_statement",
    ),
    "operating_cash_flow": TemplateMetricSpec(
        metric_id="operating_cash_flow",
        label="Operating Cash Flow",
        source_kind="line_item",
        required_line_items=(("cash_flow", "operating_cash_flow"),),
        quality_domain="cash_flow",
    ),
    "capital_expenditure": TemplateMetricSpec(
        metric_id="capital_expenditure",
        label="Capital Expenditure",
        source_kind="line_item",
        required_line_items=(("cash_flow", "capital_expenditure"),),
        quality_domain="cash_flow",
    ),
    "free_cash_flow": TemplateMetricSpec(
        metric_id="free_cash_flow",
        label="Free Cash Flow",
        source_kind="derived",
        required_line_items=(
            ("cash_flow", "operating_cash_flow"),
            ("cash_flow", "capital_expenditure"),
        ),
        quality_domain="cash_flow",
    ),
    "free_cash_flow_growth": TemplateMetricSpec(
        metric_id="free_cash_flow_growth",
        label="Free Cash Flow Growth",
        source_kind="growth",
        required_line_items=(
            ("cash_flow", "operating_cash_flow"),
            ("cash_flow", "capital_expenditure"),
        ),
        quality_domain="cash_flow",
    ),
    "current_assets": TemplateMetricSpec(
        metric_id="current_assets",
        label="Current Assets",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "current_assets"),),
        quality_domain="balance_sheet",
    ),
    "current_liabilities": TemplateMetricSpec(
        metric_id="current_liabilities",
        label="Current Liabilities",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "current_liabilities"),),
        quality_domain="balance_sheet",
    ),
    "inventories": TemplateMetricSpec(
        metric_id="inventories",
        label="Inventories",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "inventories"),),
        quality_domain="balance_sheet",
    ),
    "trade_receivables": TemplateMetricSpec(
        metric_id="trade_receivables",
        label="Trade Receivables",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "trade_receivables"),),
        quality_domain="balance_sheet",
    ),
    "current_ratio": TemplateMetricSpec(
        metric_id="current_ratio",
        label="Current Ratio",
        source_kind="ratio",
        required_line_items=(
            ("balance_sheet", "current_assets"),
            ("balance_sheet", "current_liabilities"),
        ),
        quality_domain="balance_sheet",
    ),
    "quick_ratio": TemplateMetricSpec(
        metric_id="quick_ratio",
        label="Quick Ratio",
        source_kind="ratio",
        required_line_items=(
            ("balance_sheet", "current_assets"),
            ("balance_sheet", "inventories"),
            ("balance_sheet", "current_liabilities"),
        ),
        quality_domain="balance_sheet",
    ),
    "inventory_turnover": TemplateMetricSpec(
        metric_id="inventory_turnover",
        label="Inventory Turnover",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "cost_of_goods_sold"),
            ("balance_sheet", "inventories"),
        ),
        quality_domain="mixed",
    ),
    "receivables_turnover": TemplateMetricSpec(
        metric_id="receivables_turnover",
        label="Receivables Turnover",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "revenue_from_operations"),
            ("balance_sheet", "trade_receivables"),
        ),
        quality_domain="mixed",
    ),
    "total_assets": TemplateMetricSpec(
        metric_id="total_assets",
        label="Total Assets",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "total_assets"),),
        quality_domain="balance_sheet",
    ),
    "total_equity": TemplateMetricSpec(
        metric_id="total_equity",
        label="Total Equity",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "total_equity"),),
        quality_domain="balance_sheet",
    ),
    "total_debt": TemplateMetricSpec(
        metric_id="total_debt",
        label="Total Debt",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "total_debt"),),
        quality_domain="balance_sheet",
    ),
    "eps": TemplateMetricSpec(
        metric_id="eps",
        label="Diluted EPS",
        source_kind="ratio",
        required_line_items=(
            ("income_statement", "profit_after_tax"),
            ("income_statement", "weighted_average_diluted_shares"),
        ),
        quality_domain="income_statement",
    ),
    "book_value_per_share": TemplateMetricSpec(
        metric_id="book_value_per_share",
        label="Book Value Per Share",
        source_kind="derived",
        required_line_items=(
            ("balance_sheet", "total_equity"),
            ("income_statement", "weighted_average_diluted_shares"),
        ),
        quality_domain="mixed",
    ),
    "net_interest_income": TemplateMetricSpec(
        metric_id="net_interest_income",
        label="Net Interest Income (NII)",
        source_kind="line_item",
        required_line_items=(("income_statement", "net_interest_income"),),
        quality_domain="income_statement",
    ),
    "net_interest_margin": TemplateMetricSpec(
        metric_id="net_interest_margin",
        label="Net Interest Margin (NIM)",
        source_kind="line_item",
        required_line_items=(("income_statement", "net_interest_margin"),),
        quality_domain="income_statement",
    ),
    "gross_npa": TemplateMetricSpec(
        metric_id="gross_npa",
        label="Gross NPA",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "gross_npa"),),
        quality_domain="balance_sheet",
    ),
    "net_npa": TemplateMetricSpec(
        metric_id="net_npa",
        label="Net NPA",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "net_npa"),),
        quality_domain="balance_sheet",
    ),
    "provision_coverage_ratio": TemplateMetricSpec(
        metric_id="provision_coverage_ratio",
        label="Provision Coverage Ratio",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "provision_coverage_ratio"),),
        quality_domain="balance_sheet",
    ),
    "credit_cost": TemplateMetricSpec(
        metric_id="credit_cost",
        label="Credit Cost",
        source_kind="line_item",
        required_line_items=(("income_statement", "credit_cost"),),
        quality_domain="income_statement",
    ),
    "capital_adequacy_ratio": TemplateMetricSpec(
        metric_id="capital_adequacy_ratio",
        label="Capital Adequacy Ratio (CRAR)",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "capital_adequacy_ratio"),),
        quality_domain="regulatory",
    ),
    "loan_book_growth": TemplateMetricSpec(
        metric_id="loan_book_growth",
        label="Loan Book Growth",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "loan_book_growth"),),
        quality_domain="balance_sheet",
    ),
    "deposit_growth": TemplateMetricSpec(
        metric_id="deposit_growth",
        label="Deposit Growth",
        source_kind="line_item",
        required_line_items=(("balance_sheet", "deposit_growth"),),
        quality_domain="balance_sheet",
        notes="Applicable to deposit-taking banks and deposit-taking NBFCs.",
    ),
    "cost_to_income_ratio": TemplateMetricSpec(
        metric_id="cost_to_income_ratio",
        label="Cost-to-Income Ratio",
        source_kind="line_item",
        required_line_items=(("income_statement", "cost_to_income_ratio"),),
        quality_domain="income_statement",
    ),
}


def blocking_rules_for_metric(metric_id: str) -> tuple[str, ...]:
    """Return T10 rule IDs that block a metric when failed."""
    spec = METRIC_REGISTRY[metric_id]
    return _DOMAIN_BLOCKERS[spec.quality_domain]


NON_FINANCIAL_OPERATING_TEMPLATE = SectorTemplateDefinition(
    template_id="non_financial_operating_company",
    name="Non-financial operating company",
    description=(
        "Template for manufacturing, services, consumer, industrial, technology, and "
        "other non-financial operating businesses evaluated on operating cash flows, "
        "margins, capital efficiency, and working capital."
    ),
    definition_version=CATALOGUE_VERSION,
    revision="1.0.0",
    effective_date=date(2026, 12, 8),
    applicable_classifications=(
        "non_financial_operating_company",
        "manufacturing",
        "industrials",
        "consumer_goods",
        "information_technology",
        "healthcare",
        "utilities",
        "materials",
        "telecom",
    ),
    required_metrics=(
        "revenue_from_operations",
        "ebit",
        "profit_after_tax",
        "operating_cash_flow",
        "total_assets",
        "total_equity",
        "total_debt",
        "roe",
        "roa",
        "debt_to_equity",
        "eps",
    ),
    optional_metrics=(
        "revenue_growth",
        "gross_profit",
        "gross_profit_margin",
        "ebitda",
        "ebitda_margin",
        "operating_profit_margin",
        "net_profit_margin",
        "roce",
        "interest_coverage",
        "capital_expenditure",
        "free_cash_flow",
        "current_assets",
        "current_liabilities",
        "inventories",
        "trade_receivables",
        "current_ratio",
        "quick_ratio",
        "inventory_turnover",
        "receivables_turnover",
    ),
    inapplicable_metrics=(
        "net_interest_income",
        "net_interest_margin",
        "gross_npa",
        "net_npa",
        "provision_coverage_ratio",
        "credit_cost",
        "capital_adequacy_ratio",
        "loan_book_growth",
        "deposit_growth",
        "cost_to_income_ratio",
    ),
    valuation_methods=(
        ValuationMethodSpec(
            method_id="fcff_dcf",
            name="FCFF Discounted Cash Flow",
            suitability="eligible",
            rationale=(
                "Eligible for non-financial operating companies when operating cash flow, "
                "capital expenditure, working capital, and WACC assumptions are available."
            ),
            required_metrics=(
                "revenue_from_operations",
                "ebit",
                "operating_cash_flow",
                "capital_expenditure",
                "total_debt",
            ),
            limitations=(
                "Requires forward cash-flow, reinvestment, and discount-rate assumptions.",
                "Sensitive to terminal growth and cyclical working-capital swings.",
            ),
        ),
        ValuationMethodSpec(
            method_id="ev_ebitda",
            name="EV / EBITDA",
            suitability="eligible",
            rationale=(
                "Eligible where EBITDA is positive, meaningful, and comparable across peers."
            ),
            required_metrics=("ebitda", "total_debt"),
            limitations=(
                "Ignores capital-intensity differences and working-capital requirements.",
                "Not meaningful when EBITDA is negative or near zero.",
            ),
        ),
        ValuationMethodSpec(
            method_id="pe",
            name="Price / Earnings (P/E)",
            suitability="eligible",
            rationale=(
                "Eligible where net earnings and diluted EPS are positive and not distorted "
                "by one-off items."
            ),
            required_metrics=("profit_after_tax", "eps"),
            limitations=(
                "Not meaningful for loss-making periods.",
                "Affected by capital structure and non-operating items.",
            ),
        ),
        ValuationMethodSpec(
            method_id="pb",
            name="Price / Book (P/B)",
            suitability="secondary",
            rationale=(
                "Secondary or limited for operating companies; useful mainly for "
                "asset-heavy industries and less informative for asset-light businesses."
            ),
            required_metrics=("total_equity", "book_value_per_share"),
            limitations=(
                "Intangibles, brand value, and historical-cost accounting limit comparability.",
            ),
        ),
        ValuationMethodSpec(
            method_id="ddm",
            name="Dividend Discount Model (DDM)",
            suitability="limited",
            rationale=(
                "Limited to mature operating companies with a consistent dividend policy "
                "and well-supported payout assumptions."
            ),
            required_metrics=("profit_after_tax", "operating_cash_flow"),
            limitations=(
                "Understates value for companies retaining cash or returning capital via buybacks.",
                "Requires verified historical dividend per share and payout assumptions.",
            ),
        ),
        ValuationMethodSpec(
            method_id="residual_income",
            name="Residual Income / Excess Return Model",
            suitability="secondary",
            rationale=(
                "Secondary approach for non-financial operating companies; FCFF DCF and "
                "operating multiples are typically preferred."
            ),
            required_metrics=("total_equity", "profit_after_tax", "roe"),
            limitations=(
                "Requires clean-surplus accounting and explicit cost-of-equity assumptions.",
            ),
        ),
    ),
    required_input_data=(
        "Audited or exchange-filed income statement, balance sheet, and cash flow statement",
        "Diluted share count and debt/cash breakdown",
        "T10 quality validation pass on core statement identities and provenance",
    ),
    known_limitations=(
        "Does not distinguish sub-sector nuances (e.g., SaaS vs. heavy industrials) beyond "
        "optional metric availability.",
        "Valuation calculations and market-price multiples are deferred to T15.",
    ),
    change_history=(
        TemplateChangeEntry(
            revision="1.0.0",
            effective_date=date(2026, 12, 8),
            summary="Initial T14 non-financial operating company template.",
        ),
    ),
)

LENDER_NBFC_TEMPLATE = SectorTemplateDefinition(
    template_id="lender_nbfc",
    name="Lender / NBFC",
    description=(
        "Template for scheduled commercial banks, small finance banks, and NBFCs where "
        "interest, funding liabilities, credit costs, asset quality (NPA), and regulatory "
        "capital adequacy drive financial analysis."
    ),
    definition_version=CATALOGUE_VERSION,
    revision="1.0.0",
    effective_date=date(2026, 12, 8),
    applicable_classifications=(
        "lender_nbfc",
        "banking",
        "banks",
        "nbfc",
        "housing_finance",
        "microfinance",
    ),
    required_metrics=(
        "net_interest_income",
        "profit_after_tax",
        "total_assets",
        "total_equity",
        "roa",
        "roe",
        "gross_npa",
        "net_npa",
        "capital_adequacy_ratio",
        "eps",
        "book_value_per_share",
    ),
    optional_metrics=(
        "net_interest_margin",
        "provision_coverage_ratio",
        "credit_cost",
        "loan_book_growth",
        "deposit_growth",
        "cost_to_income_ratio",
        "total_debt",
        "debt_to_equity",
    ),
    inapplicable_metrics=(
        "gross_profit",
        "gross_profit_margin",
        "ebitda",
        "ebitda_margin",
        "ebit",
        "operating_profit_margin",
        "capital_expenditure",
        "free_cash_flow",
        "free_cash_flow_growth",
        "inventories",
        "current_assets",
        "current_liabilities",
        "current_ratio",
        "quick_ratio",
        "inventory_turnover",
        "receivables_turnover",
        "roce",
    ),
    valuation_methods=(
        ValuationMethodSpec(
            method_id="pb",
            name="Price / Book (P/B)",
            suitability="primary",
            rationale=(
                "Primary valuation method for lenders/NBFCs when book value and asset-quality "
                "disclosures (GNPA, NNPA, PCR, CRAR) are sufficiently reliable."
            ),
            required_metrics=(
                "total_equity",
                "book_value_per_share",
                "roe",
                "gross_npa",
                "net_npa",
                "capital_adequacy_ratio",
            ),
            limitations=(
                "Book value reliability depends on accurate NPA recognition and provisioning.",
            ),
        ),
        ValuationMethodSpec(
            method_id="residual_income",
            name="Residual Income / Excess Return Model",
            suitability="eligible",
            rationale=(
                "Eligible intrinsic valuation approach for lenders, directly modeling ROE "
                "spreads over cost of equity against book value."
            ),
            required_metrics=(
                "total_equity",
                "profit_after_tax",
                "roe",
                "capital_adequacy_ratio",
            ),
            limitations=(
                "Requires regulatory capital retention and cost-of-equity assumptions.",
            ),
        ),
        ValuationMethodSpec(
            method_id="ddm",
            name="Dividend Discount Model (DDM)",
            suitability="limited",
            rationale=(
                "Potentially suitable where dividend payout and regulatory capital adequacy "
                "assumptions are supported."
            ),
            required_metrics=("profit_after_tax", "capital_adequacy_ratio"),
            limitations=(
                "High-growth lenders retaining capital for loan growth may have low payouts.",
            ),
        ),
        ValuationMethodSpec(
            method_id="pe",
            name="Price / Earnings (P/E)",
            suitability="secondary",
            rationale=(
                "Secondary method for lenders because reported earnings can be distorted by "
                "cyclical credit provisioning and treasury gains."
            ),
            required_metrics=("profit_after_tax", "eps"),
            limitations=(
                "Volatile credit costs can make single-period P/E misleading.",
            ),
        ),
        ValuationMethodSpec(
            method_id="fcff_dcf",
            name="FCFF Discounted Cash Flow",
            suitability="unsuitable",
            rationale=(
                "Unsuitable as a default method for lenders because debt and operating funding "
                "are integral to the business model and cannot be separated from operations."
            ),
            required_metrics=(),
            limitations=(
                "Working capital and debt/capex definitions do not apply to "
                "financial balance sheets.",
            ),
        ),
        ValuationMethodSpec(
            method_id="ev_ebitda",
            name="EV / EBITDA",
            suitability="unsuitable",
            rationale=(
                "Unsuitable as a primary lender valuation method because interest is an "
                "operating input/output and EBITDA/Enterprise Value are not meaningful."
            ),
            required_metrics=(),
            limitations=(
                "Interest expense cannot be excluded as purely non-operating financing cost.",
            ),
        ),
    ),
    required_input_data=(
        "Financial statements with net interest income, PAT, total assets, and total equity",
        "Asset quality and regulatory disclosures (Gross NPA, Net NPA, CRAR)",
        "T10 quality validation pass on statement identities and provenance",
    ),
    known_limitations=(
        "Deposit growth applies to banks and deposit-taking NBFCs; non-deposit NBFCs may "
        "legitimately omit deposits.",
        "Lender-specific asset-quality keys remain explicitly unavailable until ingested.",
    ),
    change_history=(
        TemplateChangeEntry(
            revision="1.0.0",
            effective_date=date(2026, 12, 8),
            summary="Initial T14 lender / NBFC template.",
        ),
    ),
)

TEMPLATE_CATALOGUE: dict[str, SectorTemplateDefinition] = {
    NON_FINANCIAL_OPERATING_TEMPLATE.template_id: NON_FINANCIAL_OPERATING_TEMPLATE,
    LENDER_NBFC_TEMPLATE.template_id: LENDER_NBFC_TEMPLATE,
}

EXACT_CLASSIFICATION_MAP: dict[str, str] = {
    classification: template.template_id
    for template in TEMPLATE_CATALOGUE.values()
    for classification in template.applicable_classifications
}
