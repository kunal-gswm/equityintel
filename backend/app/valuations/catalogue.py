"""Centralized valuation method catalogue for Stage 1 (T15) and deferred Stage 2."""

from dataclasses import dataclass

FORMULA_VERSION = "valuation.v1"


@dataclass(frozen=True)
class ValuationMethodCatalogEntry:
    """Metadata describing a valuation method's stage, scope, and formula summary."""

    method_id: str
    name: str
    stage: str  # "stage_1" | "stage_2_deferred"
    formula_version: str
    formula_summary: str
    notes: str | None = None


VALUATION_METHOD_CATALOGUE: tuple[ValuationMethodCatalogEntry, ...] = (
    ValuationMethodCatalogEntry(
        method_id="pe",
        name="Price / Earnings (P/E)",
        stage="stage_1",
        formula_version=FORMULA_VERSION,
        formula_summary="P_close / (diluted_eps * cum_split_bonus_factor)",
        notes="Annual diluted EPS only; negative or zero EPS returns not_calculable.",
    ),
    ValuationMethodCatalogEntry(
        method_id="pb",
        name="Price / Book (P/B)",
        stage="stage_1",
        formula_version=FORMULA_VERSION,
        formula_summary=(
            "P_close / (total_equity / (closing_diluted_shares / cum_split_bonus_factor))"
        ),
        notes=(
            "Requires closing_diluted_shares; Lender/NBFC strictly requires gross_npa, "
            "net_npa, and capital_adequacy_ratio."
        ),
    ),
    ValuationMethodCatalogEntry(
        method_id="fcff_dcf",
        name="FCFF Discounted Cash Flow",
        stage="stage_1",
        formula_version=FORMULA_VERSION,
        formula_summary=(
            "EV = sum(PV(FCFF_t)) + PV(TV_N); Equity = EV - (total_debt - cash_and_equivalents)"
        ),
        notes=(
            "Requires explicit assumptions (no defaults) and exclusive WACC method; "
            "unsuitable for Lender/NBFC."
        ),
    ),
    ValuationMethodCatalogEntry(
        method_id="residual_income",
        name="Residual Income / Excess Return Model",
        stage="stage_1",
        formula_version=FORMULA_VERSION,
        formula_summary=(
            "Equity = B_0 + sum(PV(B_{t-1} * (ROE_t - r_e))) + PV(RI_N * omega / (1 + r_e - omega))"
        ),
        notes=(
            "Lender/NBFC strictly requires gross_npa, net_npa, and capital_adequacy_ratio; "
            "closing_diluted_shares required for per-share output."
        ),
    ),
    ValuationMethodCatalogEntry(
        method_id="ev_ebitda",
        name="EV / EBITDA",
        stage="stage_2_deferred",
        formula_version="deferred",
        formula_summary="EV / EBITDA",
        notes=(
            "Deferred to T15b pending canonical D&A, minority_interest, preferred_equity, "
            "and lease_liabilities in T09/T10."
        ),
    ),
    ValuationMethodCatalogEntry(
        method_id="ddm",
        name="Dividend Discount Model (DDM)",
        stage="stage_2_deferred",
        formula_version="deferred",
        formula_summary="D_0 * (1 + g) / (r_e - g)",
        notes=(
            "Deferred to T15c pending split-adjusted annual regular DPS and regular/special "
            "dividend separation."
        ),
    ),
)

STAGE_1_METHOD_IDS = frozenset({"pe", "pb", "fcff_dcf", "residual_income"})
