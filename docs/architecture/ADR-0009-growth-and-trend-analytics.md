# ADR-0009: Financial Growth and Trend Analytics

Status: Accepted  
Date: 2026-12-08  
Task: T12 — Growth and trend analytics

## Context

EQUITYINTEL needs deterministic historical growth calculations across quarterly, half-yearly, and annual financial periods without mixing reporting bases, frequencies, currencies, or units, and without substituting arbitrary older periods when expected comparison periods are missing.

## Growth Metric Catalogue (`growth.v1`)

1. `revenue_growth`: `income_statement.revenue_from_operations`
2. `operating_profit_growth`: `income_statement.ebit`
3. `net_profit_growth`: `income_statement.profit_after_tax`
4. `eps_growth`: T11 `eps` (`RatioResult` with `status = 'calculated'`) or `income_statement.eps`
5. `total_assets_growth`: `balance_sheet.total_assets`
6. `total_equity_growth`: `balance_sheet.total_equity`
7. `total_debt_growth`: `balance_sheet.total_debt`
8. `operating_cash_flow_growth`: `cash_flow.operating_cash_flow`
9. `free_cash_flow_growth`: `cash_flow.operating_cash_flow` and `cash_flow.capital_expenditure`

### Free Cash Flow Sign Convention
$\text{FCF} = \text{operating\_cash\_flow} - |\text{capital\_expenditure}|$. Using $|\text{capital\_expenditure}|$ handles both negative-outflow and positive-magnitude capex reporting without mutating source values.

## Comparison-Period Selection Rules

Comparisons require identical `(company_id, reporting_basis, reporting_frequency, currency)`, matching `unit`, and compatible period duration (`|curr_days - prev_days| <= 15`):
- **`qoq`** (`quarterly`): prior period with `period_end` 75–110 days before `current.period_end`.
- **`yoy`** (`quarterly` or `half_yearly`): prior period with `period_end` 350–380 days before `current.period_end`.
- **`hoh`** (`half_yearly`): prior period with `period_end` 170–195 days before `current.period_end`.
- **`annual_yoy`** (`annual`): prior period with `period_end` 350–380 days before `current.period_end`.

Missing comparison periods produce `insufficient_data` rather than falling back to older periods.

## Negative, Zero-Base, and Small-Base Policies

- Formula for positive previous value: `((current - previous) / abs(previous)) * 100`.
- `previous == 0` -> `status = 'not_calculable'`, `growth_pct = None`.
- `previous < 0` -> `status = 'not_meaningful'`, `growth_pct = None` (records `absolute_change` in `inputs_json` rather than a misleading negative-base percentage).
- `previous > 0` and `current < 0` -> computed with explicit `sign_change` explanation.
- `|growth_pct| > 500%` -> computed with an explicit small-base extreme-growth note.

## T10 Quality Gating and Known Limitations

- Both `current_period` and `comparison_period` T10 `ValidationResult` rows are checked; blocking `error` rules yield `blocked_by_quality` while non-blocking warnings are preserved.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
