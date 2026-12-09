"""Centralized, versioned catalogue of principle-inspired assessment frameworks."""

from dataclasses import dataclass
from typing import Any

from app.quality import rules as quality_rules

CATALOGUE_VERSION = "frameworks.v1"
CATALOGUE_REVISION = "1.0.0"

_PROVENANCE_BLOCKERS = (
    quality_rules.PRV_RETRIEVAL_STATUS,
    quality_rules.PRV_LICENSING_STATUS,
)
DOMAIN_REQUIRED_RULES: dict[str, tuple[str, ...]] = {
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
    "valuation": (),
    "risk": (),
}


@dataclass(frozen=True)
class CriterionDefinition:
    """Declarative specification for a single principle-inspired checklist criterion."""

    criterion_id: str
    framework_id: str
    name: str
    definition: str
    evaluation_logic: str
    required_evidence: tuple[str, ...]
    metric_ids: tuple[str, ...]
    applicable_templates: tuple[str, ...]
    quality_domain: str
    status_interpretation: str
    explanation_template: str
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class FrameworkDefinition:
    """Metadata for a principle-inspired analytical checklist framework."""

    framework_id: str
    name: str
    disclaimer: str
    description: str
    catalogue_version: str
    revision: str


FRAMEWORK_CATALOGUE: tuple[FrameworkDefinition, ...] = (
    FrameworkDefinition(
        framework_id="buffett_inspired",
        name="Buffett-Inspired Quality & Durability Checklist",
        disclaimer=(
            "Principle-inspired analytical checklist; not an endorsement, simulation, or "
            "representation of Warren Buffett's judgment."
        ),
        description=(
            "Evaluates profitability durability, return on equity/capital, conservative debt "
            "and interest coverage, cash-flow quality, and revenue/earnings resilience."
        ),
        catalogue_version=CATALOGUE_VERSION,
        revision=CATALOGUE_REVISION,
    ),
    FrameworkDefinition(
        framework_id="graham_inspired",
        name="Graham-Inspired Financial Strength & Margin-of-Safety Checklist",
        disclaimer=(
            "Principle-inspired analytical checklist; not an endorsement, simulation, or "
            "representation of Benjamin Graham's judgment."
        ),
        description=(
            "Evaluates balance-sheet liquidity and leverage, multi-year earnings consistency, "
            "valuation multiple discipline, and margin of safety against intrinsic value."
        ),
        catalogue_version=CATALOGUE_VERSION,
        revision=CATALOGUE_REVISION,
    ),
    FrameworkDefinition(
        framework_id="lynch_inspired",
        name="Lynch-Inspired Growth & GARP Checklist",
        disclaimer=(
            "Principle-inspired analytical checklist; not an endorsement, simulation, or "
            "representation of Peter Lynch's judgment."
        ),
        description=(
            "Evaluates revenue/EPS growth, multi-period growth consistency, debt relative to "
            "equity, and PEG ratio discipline."
        ),
        catalogue_version=CATALOGUE_VERSION,
        revision=CATALOGUE_REVISION,
    ),
    FrameworkDefinition(
        framework_id="dimon_inspired_risk",
        name="Dimon-Inspired Fortress Balance Sheet & Risk Checklist",
        disclaimer=(
            "Principle-inspired risk checklist; not an endorsement, simulation, or "
            "representation of Jamie Dimon's judgment."
        ),
        description=(
            "Evaluates liquidity/funding, lender credit quality and capital adequacy, "
            "governance/disclosure controls, and macro/stress resilience from T16."
        ),
        catalogue_version=CATALOGUE_VERSION,
        revision=CATALOGUE_REVISION,
    ),
)

CRITERION_CATALOGUE: tuple[CriterionDefinition, ...] = (
    # Buffett-inspired
    CriterionDefinition(
        criterion_id="BUF_PROFITABILITY_CONSISTENCY",
        framework_id="buffett_inspired",
        name="Profitability and Consistency",
        definition="Checks operating (or lender net) profit margin strength.",
        evaluation_logic=(
            "Operating: T11 operating_profit_margin >= 15% pass, >= 8% concern, < 8% fail. "
            "Lender: T11 net_profit_margin >= 15% pass, >= 8% concern, < 8% fail."
        ),
        required_evidence=("ratio.operating_profit_margin or ratio.net_profit_margin",),
        metric_ids=("operating_profit_margin", "net_profit_margin"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="income_statement",
        status_interpretation="Pass indicates strong period margin; fail indicates weak/negative.",
        explanation_template="Evaluated canonical margin {value} against 15%/8% thresholds.",
        limitations=("Single-period margin does not capture multi-cycle competitive moats.",),
    ),
    CriterionDefinition(
        criterion_id="BUF_ROE_AND_CAPITAL_EFFICIENCY",
        framework_id="buffett_inspired",
        name="Return on Equity and Capital Efficiency",
        definition="Checks ROE (all) and ROCE (operating companies) from T11.",
        evaluation_logic=(
            "ROE >= 15% pass, >= 10% concern, < 10% fail; Operating also checks ROCE >= 15%/10%."
        ),
        required_evidence=("ratio.roe", "ratio.roce (operating)"),
        metric_ids=("roe", "roce"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="mixed",
        status_interpretation="Pass requires >= 15% on applicable return ratios.",
        explanation_template="Evaluated canonical ROE/ROCE against 15%/10% thresholds.",
        limitations=("Accounting ROE can be elevated by high leverage.",),
    ),
    CriterionDefinition(
        criterion_id="BUF_DEBT_AND_INTEREST_COVERAGE",
        framework_id="buffett_inspired",
        name="Conservative Debt and Interest Coverage",
        definition="Checks balance-sheet leverage and EBIT interest coverage for operating firms.",
        evaluation_logic=(
            "debt_to_equity <= 0.5 and interest_coverage >= 5.0 pass; "
            "<= 1.0 and >= 2.5 concern; else fail."
        ),
        required_evidence=("ratio.debt_to_equity", "ratio.interest_coverage"),
        metric_ids=("debt_to_equity", "interest_coverage"),
        applicable_templates=("non_financial_operating_company",),
        quality_domain="mixed",
        status_interpretation="Pass reflects low leverage and strong interest-coverage buffer.",
        explanation_template="Evaluated debt_to_equity and interest_coverage.",
        limitations=("Not applicable to lenders/NBFCs whose funding liabilities are operational.",),
    ),
    CriterionDefinition(
        criterion_id="BUF_OCF_AND_EARNINGS_QUALITY",
        framework_id="buffett_inspired",
        name="Operating Cash Flow and Earnings Quality",
        definition="Checks whether operating cash flow converts accounting net profit.",
        evaluation_logic=(
            "OCF > 0 and OCF >= PAT pass; OCF > 0 and OCF < PAT concern; OCF <= 0 fail."
        ),
        required_evidence=("cash_flow.operating_cash_flow", "income_statement.profit_after_tax"),
        metric_ids=("operating_cash_flow", "profit_after_tax"),
        applicable_templates=("non_financial_operating_company",),
        quality_domain="cash_flow",
        status_interpretation="Pass indicates accounting profit is backed by operating cash.",
        explanation_template="Compared operating_cash_flow against profit_after_tax.",
        limitations=("Working-capital timing in a single year can cause temporary divergence.",),
    ),
    CriterionDefinition(
        criterion_id="BUF_RESILIENCE_AND_GROWTH",
        framework_id="buffett_inspired",
        name="Revenue and Earnings Resilience",
        definition="Checks T12 revenue_growth and net_profit_growth stability.",
        evaluation_logic="Both >= 5% pass; both >= 0% concern; either < 0% fail.",
        required_evidence=("growth.revenue_growth", "growth.net_profit_growth"),
        metric_ids=("revenue_growth", "net_profit_growth"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="income_statement",
        status_interpretation="Pass indicates positive top-line and bottom-line expansion.",
        explanation_template="Evaluated T12 revenue_growth and net_profit_growth.",
        limitations=("Requires at least two comparable T09 periods.",),
    ),
    # Graham-inspired
    CriterionDefinition(
        criterion_id="GRH_FINANCIAL_STRENGTH_LIQUIDITY",
        framework_id="graham_inspired",
        name="Financial Strength and Liquidity",
        definition="Checks current_ratio and debt_to_equity for operating companies.",
        evaluation_logic=(
            "current_ratio >= 2.0 and debt_to_equity <= 1.0 pass; "
            ">= 1.25 and <= 1.5 concern; else fail."
        ),
        required_evidence=("ratio.current_ratio", "ratio.debt_to_equity"),
        metric_ids=("current_ratio", "debt_to_equity"),
        applicable_templates=("non_financial_operating_company",),
        quality_domain="balance_sheet",
        status_interpretation="Pass reflects defensive short-term liquidity and moderate debt.",
        explanation_template="Evaluated current_ratio and debt_to_equity.",
        limitations=("Inapplicable to lenders/NBFCs.",),
    ),
    CriterionDefinition(
        criterion_id="GRH_EARNINGS_CONSISTENCY",
        framework_id="graham_inspired",
        name="Multi-Year Earnings Consistency",
        definition="Checks positive profit_after_tax across up to 3 annual periods (>=2 required).",
        evaluation_logic="All positive pass; 1 non-positive concern; >=2 non-positive fail.",
        required_evidence=(">=2 annual financial_periods with income_statement.profit_after_tax",),
        metric_ids=("profit_after_tax",),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="income_statement",
        status_interpretation="Pass indicates consistent annual profitability.",
        explanation_template="Evaluated profit_after_tax across available annual periods.",
        limitations=("Requires at least 2 validated annual periods.",),
    ),
    CriterionDefinition(
        criterion_id="GRH_VALUATION_MULTIPLES",
        framework_id="graham_inspired",
        name="Valuation Multiple Discipline",
        definition="Checks T15 P/E and P/B against conservative multiple ceilings.",
        evaluation_logic=(
            "Operating: P/E <= 15 and P/B <= 1.5 pass; <= 25 and <= 3.0 concern; "
            "<= 0 or above ceiling fail. "
            "Lender: P/B <= 1.5 pass, <= 3.0 concern, <= 0 or > 3.0 fail."
        ),
        required_evidence=("valuation.pe (operating)", "valuation.pb"),
        metric_ids=("pe", "pb"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="valuation",
        status_interpretation="Pass indicates multiples within conservative valuation bounds.",
        explanation_template="Evaluated latest calculated T15 valuation multiples.",
        limitations=("Depends on T15 ValuationRun availability and market price freshness.",),
    ),
    CriterionDefinition(
        criterion_id="GRH_MARGIN_OF_SAFETY",
        framework_id="graham_inspired",
        name="Margin of Safety vs Intrinsic Value",
        definition="Compares T15 intrinsic value per share against latest EOD close price.",
        evaluation_logic=(
            "MOS = (intrinsic - price)/intrinsic: >= 30% pass, > 0% concern, <= 0% fail."
        ),
        required_evidence=("valuation.fcff_dcf or valuation.residual_income", "market.close"),
        metric_ids=("intrinsic_value_per_share", "close"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="valuation",
        status_interpretation="Pass indicates >= 30% discount to T15 intrinsic value per share.",
        explanation_template="Evaluated margin of safety from T15 intrinsic value and EOD close.",
        limitations=("Intrinsic value reflects user-supplied T15 assumptions, not certainty.",),
    ),
    # Lynch-inspired
    CriterionDefinition(
        criterion_id="LYN_REVENUE_AND_EARNINGS_GROWTH",
        framework_id="lynch_inspired",
        name="Revenue and Earnings Growth",
        definition="Checks T12 revenue_growth and eps_growth (or net_profit_growth).",
        evaluation_logic="Both >= 15% pass; both >= 5% concern; either < 5% fail.",
        required_evidence=(
            "growth.revenue_growth",
            "growth.eps_growth or growth.net_profit_growth",
        ),
        metric_ids=("revenue_growth", "eps_growth", "net_profit_growth"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="income_statement",
        status_interpretation="Pass indicates strong top-line and earnings expansion.",
        explanation_template="Evaluated T12 revenue and earnings growth.",
        limitations=("Single-period YoY growth may reflect cyclical rebounds.",),
    ),
    CriterionDefinition(
        criterion_id="LYN_GROWTH_CONSISTENCY",
        framework_id="lynch_inspired",
        name="Growth Consistency and Deterioration Check",
        definition="Checks >= 2 T12 annual/YoY net_profit_growth observations for deterioration.",
        evaluation_logic="All positive pass; mixed concern; all negative or deteriorating fail.",
        required_evidence=(">=2 T12 net_profit_growth results",),
        metric_ids=("net_profit_growth",),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="income_statement",
        status_interpretation="Pass indicates sustained positive earnings growth.",
        explanation_template="Evaluated multi-period T12 net_profit_growth trend.",
        limitations=("Requires at least 2 historical T12 growth observations.",),
    ),
    CriterionDefinition(
        criterion_id="LYN_DEBT_VS_PERFORMANCE",
        framework_id="lynch_inspired",
        name="Debt Relative to Equity",
        definition="Checks T11 debt_to_equity for operating companies.",
        evaluation_logic="debt_to_equity <= 0.8 pass; <= 1.5 concern; > 1.5 or < 0 fail.",
        required_evidence=("ratio.debt_to_equity",),
        metric_ids=("debt_to_equity",),
        applicable_templates=("non_financial_operating_company",),
        quality_domain="balance_sheet",
        status_interpretation="Pass indicates manageable balance-sheet debt.",
        explanation_template="Evaluated T11 debt_to_equity against 0.8/1.5 thresholds.",
        limitations=("Inapplicable to lenders/NBFCs.",),
    ),
    CriterionDefinition(
        criterion_id="LYN_PEG_DISCIPLINE",
        framework_id="lynch_inspired",
        name="Growth vs Valuation (PEG)",
        definition="Checks PEG = T15 P/E divided by T12 EPS growth percentage.",
        evaluation_logic=(
            "If P/E > 0 and eps_growth > 0: PEG <= 1.0 pass, <= 1.5 concern, > 1.5 fail; "
            "P/E <= 0 or eps_growth <= 0 fail."
        ),
        required_evidence=("valuation.pe", "growth.eps_growth"),
        metric_ids=("pe", "eps_growth"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="valuation",
        status_interpretation="Pass indicates valuation multiple is reasonable relative to growth.",
        explanation_template="Evaluated PEG = P/E / eps_growth_pct.",
        limitations=("Not meaningful for cyclical or negative-growth periods.",),
    ),
    # Dimon-inspired risk lens
    CriterionDefinition(
        criterion_id="DIM_LIQUIDITY_AND_FUNDING",
        framework_id="dimon_inspired_risk",
        name="Liquidity and Funding Resilience",
        definition="Reuses T16 liquidity risk entry for operating or lender templates.",
        evaluation_logic=(
            "T16 low/low pass; medium concern; high fail; missing/unable insufficient."
        ),
        required_evidence=(
            "risk.RISK_LIQ_WORKING_CAPITAL_PRESSURE or risk.RISK_LIQ_LENDER_FUNDING_AND_ROA",
        ),
        metric_ids=("RISK_LIQ_WORKING_CAPITAL_PRESSURE", "RISK_LIQ_LENDER_FUNDING_AND_ROA"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="risk",
        status_interpretation="Pass indicates low liquidity/funding risk in T16 register.",
        explanation_template="Evaluated T16 liquidity risk register entry.",
        limitations=("Depends on a completed T16 RiskAssessmentRun.",),
    ),
    CriterionDefinition(
        criterion_id="DIM_CREDIT_AND_CAPITAL_FORTRESS",
        framework_id="dimon_inspired_risk",
        name="Lender Credit Quality and Capital Adequacy",
        definition="Reuses T16 NPA and CRAR risk entries for lenders/NBFCs.",
        evaluation_logic="Both low/low pass; either medium concern; either high fail.",
        required_evidence=("risk.RISK_CRD_ASSET_QUALITY_NPA", "risk.RISK_CRD_CAPITAL_ADEQUACY"),
        metric_ids=("RISK_CRD_ASSET_QUALITY_NPA", "RISK_CRD_CAPITAL_ADEQUACY"),
        applicable_templates=("lender_nbfc",),
        quality_domain="risk",
        status_interpretation="Pass indicates strong asset quality and regulatory capital.",
        explanation_template="Evaluated T16 lender credit and capital adequacy entries.",
        limitations=("Applicable only to lenders/NBFCs.",),
    ),
    CriterionDefinition(
        criterion_id="DIM_LEVERAGE_AND_COVERAGE",
        framework_id="dimon_inspired_risk",
        name="Operating Leverage and Coverage Fortress",
        definition="Reuses T16 leverage and interest-coverage risk entries for operating firms.",
        evaluation_logic="Both low/low pass; either medium concern; either high fail.",
        required_evidence=("risk.RISK_FIN_HIGH_LEVERAGE", "risk.RISK_FIN_LOW_INTEREST_COVERAGE"),
        metric_ids=("RISK_FIN_HIGH_LEVERAGE", "RISK_FIN_LOW_INTEREST_COVERAGE"),
        applicable_templates=("non_financial_operating_company",),
        quality_domain="risk",
        status_interpretation="Pass indicates fortress balance-sheet leverage and coverage.",
        explanation_template="Evaluated T16 leverage and coverage risk entries.",
        limitations=("Applicable only to non-financial operating companies.",),
    ),
    CriterionDefinition(
        criterion_id="DIM_GOVERNANCE_AND_DISCLOSURE",
        framework_id="dimon_inspired_risk",
        name="Governance, Disclosure, and Concentration Controls",
        definition="Reuses T16 disclosure/quality and concentration/related-party entries.",
        evaluation_logic="Both low/low pass; either medium concern; either high fail.",
        required_evidence=(
            "risk.RISK_GOV_DISCLOSURE_AND_QUALITY",
            "risk.RISK_GOV_CONCENTRATION_AND_RELATED_PARTY",
        ),
        metric_ids=(
            "RISK_GOV_DISCLOSURE_AND_QUALITY",
            "RISK_GOV_CONCENTRATION_AND_RELATED_PARTY",
        ),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="risk",
        status_interpretation="Pass indicates clean T10 disclosure and low governance risk.",
        explanation_template="Evaluated T16 governance and disclosure risk entries.",
        limitations=("Concentration/related-party findings require explicit analyst attestation.",),
    ),
    CriterionDefinition(
        criterion_id="DIM_MACRO_AND_STRESS_RESILIENCE",
        framework_id="dimon_inspired_risk",
        name="Macro Sensitivity and Stress Resilience",
        definition="Reuses T16 macro risk entry and explicit stress-test results.",
        evaluation_logic=(
            "Requires assessed macro entry and >=1 calculated stress result: "
            "low/low pass, medium concern, high fail."
        ),
        required_evidence=("risk.RISK_MAC_RATE_FX_COMMODITY", "risk.stress_results"),
        metric_ids=("RISK_MAC_RATE_FX_COMMODITY", "stress_results"),
        applicable_templates=("non_financial_operating_company", "lender_nbfc"),
        quality_domain="risk",
        status_interpretation="Pass indicates assessed low macro risk with executed stress tests.",
        explanation_template="Evaluated T16 macro exposure and stress-test outputs.",
        limitations=("Macro risk requires explicit analyst-supplied exposure input.",),
    ),
)

CRITERION_THRESHOLDS: dict[str, dict[str, Any]] = {
    "BUF_PROFITABILITY_CONSISTENCY": {
        "sector_variants": {
            "non_financial_operating_company": {"metric": "ratio.operating_profit_margin"},
            "lender_nbfc": {"metric": "ratio.net_profit_margin"},
        },
        "combination": "single",
        "pass": {"op": "gte", "value": "0.15"},
        "concern": {"op": "gte_and_lt", "min_inclusive": "0.08", "max_exclusive": "0.15"},
        "fail": {"op": "lt", "value": "0.08", "includes_zero_and_negative": True},
        "insufficient": ["missing_period", "t10_income_statement_gate", "missing_ratio"],
    },
    "BUF_ROE_AND_CAPITAL_EFFICIENCY": {
        "sector_variants": {
            "non_financial_operating_company": {
                "metrics": ["ratio.roe", "ratio.roce"],
                "combination": "all",
            },
            "lender_nbfc": {"metrics": ["ratio.roe"], "combination": "single"},
        },
        "pass": {"all_metrics": {"op": "gte", "value": "0.15"}},
        "concern": {"all_metrics": {"op": "gte", "value": "0.10"}, "not_pass": True},
        "fail": {"any_metric": {"op": "lt", "value": "0.10", "includes_zero_and_negative": True}},
        "insufficient": ["missing_period", "t10_mixed_gate", "missing_roe_or_roce"],
    },
    "BUF_DEBT_AND_INTEREST_COVERAGE": {
        "sector_variants": {
            "non_financial_operating_company": {
                "metrics": ["ratio.debt_to_equity", "ratio.interest_coverage"],
                "combination": "all",
            },
            "lender_nbfc": {"applicable": False},
        },
        "pass": {
            "debt_to_equity": {"min_inclusive": "0", "max_inclusive": "0.5"},
            "interest_coverage": {"op": "gte", "value": "5.0"},
        },
        "concern": {
            "debt_to_equity": {"min_inclusive": "0", "max_inclusive": "1.0"},
            "interest_coverage": {"op": "gte", "value": "2.5"},
            "not_pass": True,
        },
        "fail": {
            "any_of": [
                {"debt_to_equity": {"lt": "0"}},
                {"debt_to_equity": {"gt": "1.0"}},
                {"interest_coverage": {"lt": "2.5", "includes_zero_and_negative": True}},
            ]
        },
        "insufficient": [
            "missing_period",
            "t10_mixed_gate",
            "missing_debt_to_equity_or_interest_coverage",
        ],
    },
    "BUF_OCF_AND_EARNINGS_QUALITY": {
        "sector_variants": {
            "non_financial_operating_company": {
                "metrics": ["cash_flow.operating_cash_flow", "income_statement.profit_after_tax"],
                "combination": "comparison",
            },
            "lender_nbfc": {"applicable": False},
        },
        "pass": {"operating_cash_flow": {"gt": "0", "gte_metric": "profit_after_tax"}},
        "concern": {"operating_cash_flow": {"gt": "0", "lt_metric": "profit_after_tax"}},
        "fail": {"operating_cash_flow": {"lte": "0", "includes_zero_and_negative": True}},
        "insufficient": [
            "missing_period",
            "t10_cash_flow_gate",
            "missing_ocf_or_pat",
            "unit_mismatch",
        ],
    },
    "BUF_RESILIENCE_AND_GROWTH": {
        "metrics": ["growth.revenue_growth", "growth.net_profit_growth"],
        "combination": "all",
        "pass": {"all_metrics_pct": {"op": "gte", "value": "5"}},
        "concern": {"all_metrics_pct": {"op": "gte", "value": "0"}, "not_pass": True},
        "fail": {"any_metric_pct": {"op": "lt", "value": "0"}},
        "insufficient": [
            "missing_period",
            "t10_income_statement_gate",
            "missing_revenue_or_net_profit_growth",
        ],
    },
    "GRH_FINANCIAL_STRENGTH_LIQUIDITY": {
        "sector_variants": {
            "non_financial_operating_company": {
                "metrics": ["ratio.current_ratio", "ratio.debt_to_equity"],
                "combination": "all",
            },
            "lender_nbfc": {"applicable": False},
        },
        "pass": {
            "current_ratio": {"op": "gte", "value": "2.0"},
            "debt_to_equity": {"min_inclusive": "0", "max_inclusive": "1.0"},
        },
        "concern": {
            "current_ratio": {"op": "gte", "value": "1.25"},
            "debt_to_equity": {"min_inclusive": "0", "max_inclusive": "1.5"},
            "not_pass": True,
        },
        "fail": {
            "any_of": [
                {"current_ratio": {"lt": "1.25", "includes_zero_and_negative": True}},
                {"debt_to_equity": {"lt": "0"}},
                {"debt_to_equity": {"gt": "1.5"}},
            ]
        },
        "insufficient": [
            "missing_period",
            "t10_balance_sheet_gate",
            "missing_current_ratio_or_debt_to_equity",
        ],
    },
    "GRH_EARNINGS_CONSISTENCY": {
        "metric": "income_statement.profit_after_tax",
        "required_observations": {"min": 2, "max": 3, "frequency": "annual", "t10_validated": True},
        "non_positive_rule": {"op": "lte", "value": "0"},
        "pass": {"non_positive_count": {"op": "eq", "value": 0}},
        "concern": {"non_positive_count": {"op": "eq", "value": 1}},
        "fail": {"non_positive_count": {"op": "gte", "value": 2}},
        "insufficient": [
            "missing_period",
            "t10_income_statement_gate",
            "fewer_than_2_t10_validated_annual_periods",
        ],
    },
    "GRH_VALUATION_MULTIPLES": {
        "sector_variants": {
            "non_financial_operating_company": {
                "metrics": ["valuation.pe", "valuation.pb"],
                "combination": "all",
                "pass": {
                    "pe": {"gt": "0", "lte": "15"},
                    "pb": {"gt": "0", "lte": "1.5"},
                },
                "concern": {
                    "pe": {"gt": "0", "lte": "25"},
                    "pb": {"gt": "0", "lte": "3.0"},
                    "not_pass": True,
                },
                "fail": {
                    "any_of": [
                        {"pe": {"lte": "0", "policy": "non_positive_not_meaningful"}},
                        {"pb": {"lte": "0", "policy": "non_positive_not_meaningful"}},
                        {"pe": {"gt": "25"}},
                        {"pb": {"gt": "3.0"}},
                    ]
                },
            },
            "lender_nbfc": {
                "metrics": ["valuation.pb"],
                "combination": "single",
                "pass": {"pb": {"gt": "0", "lte": "1.5"}},
                "concern": {"pb": {"gt": "0", "lte": "3.0"}, "not_pass": True},
                "fail": {
                    "any_of": [
                        {"pb": {"lte": "0", "policy": "non_positive_not_meaningful"}},
                        {"pb": {"gt": "3.0"}},
                    ]
                },
            },
        },
        "insufficient": ["missing_calculated_pe_or_pb"],
    },
    "GRH_MARGIN_OF_SAFETY": {
        "sector_variants": {
            "non_financial_operating_company": {"valuation_method": "fcff_dcf"},
            "lender_nbfc": {"valuation_method": "residual_income"},
        },
        "formula": "(intrinsic_value_per_share - aligned_close) / intrinsic_value_per_share",
        "price_alignment": "exact_price_date_or_lte_valuation_date_for_resolved_security",
        "pass": {"mos": {"op": "gte", "value": "0.30"}},
        "concern": {"mos": {"gt": "0", "lt": "0.30"}},
        "fail": {
            "any_of": [
                {"intrinsic_value_per_share": {"lte": "0"}},
                {"mos": {"lte": "0"}},
            ]
        },
        "insufficient": [
            "ambiguous_or_missing_security_id",
            "missing_calculated_intrinsic_value",
            "valuation_security_mismatch",
            "missing_aligned_unadjusted_market_observation",
        ],
    },
    "LYN_REVENUE_AND_EARNINGS_GROWTH": {
        "metrics": ["growth.revenue_growth", "growth.eps_growth_or_net_profit_growth"],
        "earnings_fallback_order": ["eps_growth", "net_profit_growth"],
        "combination": "all",
        "pass": {"all_metrics_pct": {"op": "gte", "value": "15"}},
        "concern": {"all_metrics_pct": {"op": "gte", "value": "5"}, "not_pass": True},
        "fail": {"any_metric_pct": {"op": "lt", "value": "5", "includes_zero_and_negative": True}},
        "insufficient": [
            "missing_period",
            "t10_income_statement_gate",
            "missing_revenue_or_earnings_growth",
        ],
    },
    "LYN_GROWTH_CONSISTENCY": {
        "metric": "growth.net_profit_growth",
        "growth_type": "annual_yoy",
        "required_observations": {"min": 2, "max_evaluated": 3, "order": "newest_first"},
        "pass": {"all_recent": {"op": "gt", "value": "0"}},
        "concern": {
            "any_recent": {"op": "gt", "value": "0"},
            "latest": {"op": "gte", "value": "0"},
            "not_pass": True,
        },
        "fail": {
            "any_of": [
                {"latest": {"lt": "0"}},
                {"all_recent": {"lte": "0"}},
            ]
        },
        "insufficient": [
            "missing_period",
            "t10_income_statement_gate",
            "fewer_than_2_eligible_annual_yoy_growths",
        ],
    },
    "LYN_DEBT_VS_PERFORMANCE": {
        "sector_variants": {
            "non_financial_operating_company": {"metric": "ratio.debt_to_equity"},
            "lender_nbfc": {"applicable": False},
        },
        "combination": "single",
        "pass": {"debt_to_equity": {"min_inclusive": "0", "max_inclusive": "0.8"}},
        "concern": {
            "debt_to_equity": {"min_inclusive": "0", "max_inclusive": "1.5"},
            "not_pass": True,
        },
        "fail": {
            "any_of": [
                {"debt_to_equity": {"lt": "0"}},
                {"debt_to_equity": {"gt": "1.5"}},
            ]
        },
        "insufficient": ["missing_period", "t10_balance_sheet_gate", "missing_debt_to_equity"],
    },
    "LYN_PEG_DISCIPLINE": {
        "metrics": ["valuation.pe", "growth.eps_growth"],
        "formula": "pe / eps_growth_pct",
        "pass": {"pe": {"gt": "0"}, "eps_growth": {"gt": "0"}, "peg": {"lte": "1.0"}},
        "concern": {
            "pe": {"gt": "0"},
            "eps_growth": {"gt": "0"},
            "peg": {"gt": "1.0", "lte": "1.5"},
        },
        "fail": {
            "any_of": [
                {"pe": {"lte": "0", "policy": "non_positive_not_meaningful"}},
                {"eps_growth": {"lte": "0", "policy": "non_positive_growth_unfavorable"}},
                {"peg": {"gt": "1.5"}},
            ]
        },
        "insufficient": ["missing_calculated_pe_or_eps_growth"],
    },
    "DIM_LIQUIDITY_AND_FUNDING": {
        "sector_variants": {
            "non_financial_operating_company": {
                "risk_rules": ["RISK_LIQ_WORKING_CAPITAL_PRESSURE"]
            },
            "lender_nbfc": {"risk_rules": ["RISK_LIQ_LENDER_FUNDING_AND_ROA"]},
        },
        "combination": "worst_of",
        "pass": {"worst_risk_level": "low"},
        "concern": {"worst_risk_level": "medium"},
        "fail": {"worst_risk_level": "high"},
        "insufficient": [
            "missing_risk_assessment_run",
            "missing_or_unable_to_assess_risk_entry",
        ],
    },
    "DIM_CREDIT_AND_CAPITAL_FORTRESS": {
        "sector_variants": {
            "lender_nbfc": {
                "risk_rules": ["RISK_CRD_ASSET_QUALITY_NPA", "RISK_CRD_CAPITAL_ADEQUACY"]
            },
            "non_financial_operating_company": {"applicable": False},
        },
        "combination": "worst_of",
        "pass": {"worst_risk_level": "low"},
        "concern": {"worst_risk_level": "medium"},
        "fail": {"worst_risk_level": "high"},
        "insufficient": [
            "missing_risk_assessment_run",
            "missing_or_unable_to_assess_risk_entry",
        ],
    },
    "DIM_LEVERAGE_AND_COVERAGE": {
        "sector_variants": {
            "non_financial_operating_company": {
                "risk_rules": ["RISK_FIN_HIGH_LEVERAGE", "RISK_FIN_LOW_INTEREST_COVERAGE"]
            },
            "lender_nbfc": {"applicable": False},
        },
        "combination": "worst_of",
        "pass": {"worst_risk_level": "low"},
        "concern": {"worst_risk_level": "medium"},
        "fail": {"worst_risk_level": "high"},
        "insufficient": [
            "missing_risk_assessment_run",
            "missing_or_unable_to_assess_risk_entry",
        ],
    },
    "DIM_GOVERNANCE_AND_DISCLOSURE": {
        "risk_rules": [
            "RISK_GOV_DISCLOSURE_AND_QUALITY",
            "RISK_GOV_CONCENTRATION_AND_RELATED_PARTY",
        ],
        "combination": "worst_of",
        "pass": {"worst_risk_level": "low"},
        "concern": {"worst_risk_level": "medium"},
        "fail": {"worst_risk_level": "high"},
        "insufficient": [
            "missing_risk_assessment_run",
            "missing_or_unable_to_assess_risk_entry",
        ],
    },
    "DIM_MACRO_AND_STRESS_RESILIENCE": {
        "risk_rules": ["RISK_MAC_RATE_FX_COMMODITY"],
        "requires_calculated_stress_results": {"min": 1},
        "combination": "all",
        "pass": {"macro_risk_level": "low", "calculated_stress_count": {"gte": 1}},
        "concern": {"macro_risk_level": "medium", "calculated_stress_count": {"gte": 1}},
        "fail": {"macro_risk_level": "high", "calculated_stress_count": {"gte": 1}},
        "insufficient": [
            "missing_risk_assessment_run",
            "missing_or_unable_to_assess_macro_entry",
            "no_calculated_stress_results",
        ],
    },
}
