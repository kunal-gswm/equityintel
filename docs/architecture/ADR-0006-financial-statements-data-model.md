# ADR-0006: Financial Statements Data Model

Status: Accepted  
Date: 2026-12-08  
Task: T09 — Financial statements data model

## Context

EQUITYINTEL needs a relational foundation to store reported financial statements (income statement, balance sheet, cash flow) for NSE and BSE companies across quarterly, half-yearly, and annual periods on both standalone and consolidated bases, while preserving original reported figures, units, publication timestamps, and T06 source provenance.

## Data Model and Reporting-Period Identity

1. **`financial_periods`**
   - Uniquely identified per issuer by `(company_id, period_end, reporting_frequency, reporting_basis)` (`uq_financial_periods_identity`).
   - Enforces `period_end >= period_start` (`ck_financial_periods_dates`), `reporting_frequency IN ('quarterly', 'half_yearly', 'annual')`, and `reporting_basis IN ('standalone', 'consolidated')`.
   - `published_at` is nullable (`NULL` explicitly represents an unknown publication date).
   - Links to `companies.id` and T06 provenance (`data_source_id`, `retrieval_id`, `normalized_record_id`).

2. **`financial_line_items`**
   - Belongs to a `financial_periods` row (`ON DELETE CASCADE`) and is uniquely keyed by `(financial_period_id, statement_type, metric_key)` (`uq_financial_line_items_period_stmt_metric`).
   - Enforces `statement_type IN ('income_statement', 'balance_sheet', 'cash_flow')` and `unit IN ('units', 'thousands', 'lakhs', 'crores', 'percentage', 'per_share', 'ratio', 'other')`.

## Standalone vs. Consolidated Handling

Standalone and consolidated filings for the same `company_id` and `period_end` are stored as separate `financial_periods` rows distinguished by `reporting_basis`. Queries can filter explicitly by `reporting_basis` so standalone and consolidated figures are never silently mixed.

## Metric Standardization vs. Original Labels

Each line item pairs a canonical `metric_key` (for deterministic downstream querying) with the exact `original_label` from the source filing. Missing metrics are either absent or stored with `reported_value = NULL`; missing values are never converted to zero.

## Currency, Unit Preservation, and Decimal Storage

- Financial values use `NUMERIC(20, 4)` (`Decimal` in Python) rather than floating-point types.
- `currency` (3-letter ISO code), `unit`, `original_value_text`, and `original_unit` preserve reported values and scales verbatim without silent unit conversion in storage.

## Provenance and Known Limitations

- Every `FinancialPeriod` and `FinancialLineItem` references a validated `(data_source_id, retrieval_id, normalized_record_id)` chain from T06 (`data_sources`, `source_retrievals`, `normalized_records`), and `failed` retrievals cannot be used as provenance for stored statements.
- **Limitations**: Automated filing/XBRL ingestion, unit-scale conversion/normalization across periods, restatement linking, and ratio/fundamental calculations belong to later tasks (`T10`+). All verification runs locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
