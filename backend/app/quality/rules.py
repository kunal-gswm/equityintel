"""Centralized validation rules and configurable tolerances for financial quality checks."""

from dataclasses import dataclass
from decimal import Decimal

RULE_SET_ID = "fin_quality.v1"

# Rule IDs
STR_PERIOD_DURATION = "STR_PERIOD_DURATION"
STR_LINE_ITEMS_PRESENT = "STR_LINE_ITEMS_PRESENT"
STR_NULL_LINE_ITEMS = "STR_NULL_LINE_ITEMS"

FIN_IS_TOTAL_INCOME = "FIN_IS_TOTAL_INCOME"
FIN_IS_PROFIT_BEFORE_TAX = "FIN_IS_PROFIT_BEFORE_TAX"
FIN_BS_ACCOUNTING_IDENTITY = "FIN_BS_ACCOUNTING_IDENTITY"
FIN_CF_NET_CHANGE = "FIN_CF_NET_CHANGE"

PRV_LICENSING_STATUS = "PRV_LICENSING_STATUS"
PRV_PUBLICATION_DATE = "PRV_PUBLICATION_DATE"
PRV_RETRIEVAL_STATUS = "PRV_RETRIEVAL_STATUS"

XPR_PERIOD_GAP = "XPR_PERIOD_GAP"
XPR_LARGE_CHANGE = "XPR_LARGE_CHANGE"

# Authoritative required per-period rule IDs emitted by fin_quality.v1
REQUIRED_PERIOD_RULE_IDS: tuple[str, ...] = (
    STR_PERIOD_DURATION,
    STR_LINE_ITEMS_PRESENT,
    FIN_IS_TOTAL_INCOME,
    FIN_IS_PROFIT_BEFORE_TAX,
    FIN_BS_ACCOUNTING_IDENTITY,
    FIN_CF_NET_CHANGE,
    PRV_LICENSING_STATUS,
    PRV_PUBLICATION_DATE,
    PRV_RETRIEVAL_STATUS,
)


@dataclass(frozen=True)
class QualityThresholds:
    """Centralized tolerances and bounds for deterministic quality checks."""

    rule_set_id: str = RULE_SET_ID
    balance_sheet_abs_tolerance: Decimal = Decimal("1.0")
    balance_sheet_rel_tolerance: Decimal = Decimal("0.005")
    cash_flow_abs_tolerance: Decimal = Decimal("1.0")
    cash_flow_rel_tolerance: Decimal = Decimal("0.005")
    income_stmt_abs_tolerance: Decimal = Decimal("1.0")
    income_stmt_rel_tolerance: Decimal = Decimal("0.005")
    yoy_change_warning_threshold: Decimal = Decimal("1.00")
    quarterly_min_days: int = 80
    quarterly_max_days: int = 100
    half_yearly_min_days: int = 170
    half_yearly_max_days: int = 195
    annual_min_days: int = 350
    annual_max_days: int = 380
    quarterly_max_gap_days: int = 110
    half_yearly_max_gap_days: int = 205
    annual_max_gap_days: int = 395

    def duration_bounds(self, frequency: str) -> tuple[int, int]:
        """Return (min_days, max_days) for a reporting frequency."""
        mapping = {
            "quarterly": (self.quarterly_min_days, self.quarterly_max_days),
            "half_yearly": (self.half_yearly_min_days, self.half_yearly_max_days),
            "annual": (self.annual_min_days, self.annual_max_days),
        }
        return mapping[frequency]

    def max_gap_days(self, frequency: str) -> int:
        """Return maximum expected gap in days between consecutive period_end dates."""
        mapping = {
            "quarterly": self.quarterly_max_gap_days,
            "half_yearly": self.half_yearly_max_gap_days,
            "annual": self.annual_max_gap_days,
        }
        return mapping[frequency]
