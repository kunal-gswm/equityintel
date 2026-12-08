# ADR-0008: Fundamental Financial Ratios

Status: Accepted  
Date: 2026-12-08  
Task: T11 — Fundamental financial ratios

## Context

EQUITYINTEL needs deterministic fundamental ratios computed from T09 financial statements and gated by T10 quality-validation results without modifying original statement values or silently annualizing/converting units.

## Ratio Catalogue (`ratios.v1`) and Canonical Dependencies

1. **Profitability** (`ratio`):
   - `gross_profit_margin`: `gross_profit / revenue_from_operations` (`income_statement`, `flow`)
   - `operating_profit_margin`: `ebit / revenue_from_operations` (`income_statement`, `flow`)
   - `net_profit_margin`: `profit_after_tax / revenue_from_operations` (`income_statement`, `flow`)
   - `roa`: `profit_after_tax / total_assets` (`average_balance` when compatible prior period exists, else `point_in_time`)
   - `roe`: `profit_after_tax / total_equity` (`average_balance` or `point_in_time`)
   - `roce`: `ebit / (total_assets - current_liabilities)` (`average_balance` or `point_in_time`)
2. **Liquidity** (`balance_sheet`, `point_in_time`, `ratio`):
   - `current_ratio`: `current_assets / current_liabilities`
   - `quick_ratio`: `(current_assets - inventories) / current_liabilities`
   - `cash_ratio`: `cash_and_equivalents / current_liabilities`
3. **Leverage and Solvency**:
   - `debt_to_equity`: `total_debt / total_equity` (`balance_sheet`, `point_in_time`, `ratio`)
   - `debt_ratio`: `total_debt / total_assets` (`balance_sheet`, `point_in_time`, `ratio`)
   - `interest_coverage`: `ebit / finance_costs` (`income_statement`, `flow`, `multiple`)
4. **Efficiency** (`multiple`, `average_balance` when compatible prior period exists, else `point_in_time`):
   - `asset_turnover`: `revenue_from_operations / total_assets`
   - `inventory_turnover`: `cost_of_goods_sold / inventories`
   - `receivables_turnover`: `revenue_from_operations / trade_receivables`
5. **Per-Share**:
   - `eps`: `profit_after_tax / weighted_average_diluted_shares` (`flow`, `per_share`)

## Calculation, Average-Balance, and Period Rules

- All arithmetic uses Python `Decimal` (no binary floats), quantized to `0.000001` (`NUMERIC(20, 6)`) at persistence.
- Missing metrics yield `insufficient_data`; zero denominators yield `not_calculable`. Negative numerators or denominators (e.g., negative earnings or negative equity) are preserved with an explicit warning note when denominator is negative.
- Standalone and consolidated periods are never mixed; currencies and units must match across inputs (no silent unit conversion or annualization).
- Average balances `(opening + closing) / 2` are computed only when a prior period with matching `(company_id, reporting_basis, reporting_frequency, currency, unit)` exists.

## T10 Quality Gating

- Period-level T10 `ValidationResult` rows are inspected before calculation.
- Failed `PRV_RETRIEVAL_STATUS` or `PRV_LICENSING_STATUS` (`error`) blocks all ratios (`blocked_by_quality`).
- Failed `FIN_IS_TOTAL_INCOME` / `FIN_IS_PROFIT_BEFORE_TAX` (`error`) blocks income-statement ratios only; failed `FIN_BS_ACCOUNTING_IDENTITY` (`error`) blocks balance-sheet ratios only.
- Non-blocking warnings (e.g., `STR_PERIOD_DURATION`, `PRV_PUBLICATION_DATE`) are preserved in `validation_refs_json`.

## Known Limitations

- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
- Trailing-twelve-month (TTM) aggregation across quarters is not implemented in `ratios.v1`; flow ratios reflect the exact period's `reporting_frequency`.
