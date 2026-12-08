# ADR-0007: Financial Data Quality and Validation

Status: Accepted  
Date: 2026-12-08  
Task: T10 — Financial data quality and validation

## Context

Financial statements stored in `financial_periods` and `financial_line_items` (T09) may be incomplete, structurally unusual, arithmetically inconsistent, or linked to unverified/unknown provenance. T10 introduces a deterministic validation layer that records auditable findings without modifying original reported values.

## Validation Architecture and Rule Set (`fin_quality.v1`)

Validation rules are centralized in `backend/app/quality/rules.py` with configurable tolerances:

- **Structural checks**:
  - `STR_PERIOD_DURATION`: checks period length in days against expected bounds (`quarterly`: 80–100, `half_yearly`: 170–195, `annual`: 350–380). Unusual durations produce `warning` + `failed` rather than rejecting non-standard fiscal calendars.
  - `STR_LINE_ITEMS_PRESENT`: checks that a period has at least one line item (`insufficient_data` if empty).
  - `STR_NULL_LINE_ITEMS`: reports line items with `reported_value IS NULL` (`insufficient_data` with `info` severity) so missing disclosures remain visible.
- **Financial statement arithmetic** (tolerance: `max(abs_tol, rel_tol * max(|lhs|, |rhs|))`, default `abs_tol = 1.0`, `rel_tol = 0.005`):
  - `FIN_IS_TOTAL_INCOME`: `total_income ≈ revenue_from_operations + other_income`.
  - `FIN_IS_PROFIT_BEFORE_TAX`: `profit_before_tax ≈ total_income - total_expenses`.
  - `FIN_BS_ACCOUNTING_IDENTITY`: `total_assets ≈ total_equity_and_liabilities`.
  - `FIN_CF_NET_CHANGE`: `net_change_in_cash ≈ operating_cash_flow + investing_cash_flow + financing_cash_flow + (fx_effect_on_cash if reported)`.
- **Provenance and freshness**:
  - `PRV_LICENSING_STATUS`: flags `unknown` or `restricted` source licensing as `warning`; `prohibited` as `error` + `failed`.
  - `PRV_PUBLICATION_DATE`: flags `published_at IS NULL` as `warning` + `insufficient_data`.
  - `PRV_RETRIEVAL_STATUS`: flags `failed` retrievals as `error` + `failed`, and evaluates staleness strictly from `retrieved_at` (via T06 `evaluate_freshness`) so historical financial periods retrieved recently are not marked stale.
- **Cross-period checks**:
  - `XPR_PERIOD_GAP`: flags gaps between consecutive periods within the same `(reporting_basis, reporting_frequency)`.
  - `XPR_LARGE_CHANGE`: flags period-over-period changes exceeding `yoy_change_warning_threshold` (default `100%`) as `warning` + `failed`, never rejecting a company automatically.

## Missing-Data & Cross-Period Comparison Policies

- **Missing components**: If any required metric for an arithmetic check is absent or `NULL`, the rule returns `status = 'insufficient_data'` (never `passed` or `failed`, and missing values are never converted to zero).
- **Basis, currency, and unit isolation**: Standalone and consolidated periods are never mixed. Cross-period and arithmetic checks compare only matching `currency` and `unit` values without implicit unit conversion.

## Known Limitations

- Arithmetic checks use canonical `metric_key` names (`revenue_from_operations`, `other_income`, `total_income`, `total_expenses`, `profit_before_tax`, `total_assets`, `total_equity_and_liabilities`, `operating_cash_flow`, `investing_cash_flow`, `financing_cash_flow`, `fx_effect_on_cash`, `net_change_in_cash`); issuer-specific line items under other keys are not reconciled until mapping rules are added.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
