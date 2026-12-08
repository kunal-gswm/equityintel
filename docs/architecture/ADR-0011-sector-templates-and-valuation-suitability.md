# ADR-0011: Sector Templates and Valuation Suitability

Status: Accepted  
Date: 2026-12-08  
Task: T14 — Sector templates and valuation suitability

## Context

Equities across different business models cannot be evaluated or valued with a uniform set of financial metrics or valuation methodologies. Applying FCFF DCF or EV/EBITDA as default methods to banks and NBFCs produces misleading conclusions because debt and customer/wholesale funding are core operating inputs rather than financing structure, while working-capital and inventory metrics do not apply to financial intermediaries. Conversely, NPA, NIM, and capital-adequacy metrics do not apply to non-financial operating companies.

T14 introduces a deterministic, auditable sector-template and valuation-suitability engine without implementing valuation calculations.

## Template Design (`sector_templates.v1`)

The centralized catalogue in `backend/app/sector_templates/catalogue.py` starts with exactly two templates:

1. `non_financial_operating_company` (**Non-financial operating company**)
   - **Required metrics**: `revenue_from_operations`, `ebit`, `profit_after_tax`, `operating_cash_flow`, `total_assets`, `total_equity`, `total_debt`, `roe`, `roa`, `debt_to_equity`, `eps`.
   - **Optional metrics**: `revenue_growth`, `gross_profit`, `gross_profit_margin`, `ebitda`, `ebitda_margin`, `operating_profit_margin`, `net_profit_margin`, `roce`, `interest_coverage`, `capital_expenditure`, `free_cash_flow`, `current_assets`, `current_liabilities`, `inventories`, `trade_receivables`, `current_ratio`, `quick_ratio`, `inventory_turnover`, `receivables_turnover`.
   - **Inapplicable metrics**: `net_interest_income`, `net_interest_margin`, `gross_npa`, `net_npa`, `provision_coverage_ratio`, `credit_cost`, `capital_adequacy_ratio`, `loan_book_growth`, `deposit_growth`, `cost_to_income_ratio`.
   - **Valuation suitability**:
     - `fcff_dcf`: `eligible` (subject to cash-flow, capex, and assumption availability).
     - `ev_ebitda`: `eligible` (where EBITDA is meaningful and available).
     - `pe`: `eligible` (where earnings are positive and meaningful).
     - `pb`: `secondary` (asset-light vs. asset-heavy business dependency).
     - `ddm`: `limited` (only where dividend payout assumptions are sufficiently supported).
     - `residual_income`: `secondary` (not primary default for operating firms unless capital-intensity/accounting-book focus warrants it).

2. `lender_nbfc` (**Lender / NBFC**)
   - **Required metrics**: `net_interest_income`, `profit_after_tax`, `total_assets`, `total_equity`, `roa`, `roe`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`, `eps`, `book_value_per_share`.
   - **Optional metrics**: `net_interest_margin`, `provision_coverage_ratio`, `credit_cost`, `loan_book_growth`, `deposit_growth` (applicable for deposit-taking institutions; optional for non-deposit NBFCs), `cost_to_income_ratio`, `total_debt`, `debt_to_equity`.
   - **Inapplicable metrics**: `gross_profit`, `gross_profit_margin`, `ebitda`, `ebitda_margin`, `ebit`, `operating_profit_margin`, `capital_expenditure`, `free_cash_flow`, `free_cash_flow_growth`, `inventories`, `current_assets`, `current_liabilities`, `current_ratio`, `quick_ratio`, `inventory_turnover`, `receivables_turnover`, `roce`.
   - **Valuation suitability**:
     - `pb`: `primary` (where book value and asset-quality disclosures are sufficiently reliable).
     - `residual_income`: `eligible` (excess-return / residual-income approach suited to financial institutions).
     - `ddm`: `limited` (potentially suitable where payout and regulatory capital assumptions are supported).
     - `pe`: `secondary` (can be distorted by cyclical credit provisioning).
     - `fcff_dcf`: `unsuitable` (debt and operating funding are integral to the lending business model).
     - `ev_ebitda`: `unsuitable` (interest is an operating input/output; EBITDA and Enterprise Value are not meaningful).

## Metric Applicability, Unresolved Classification, and Quality Integration

- **No LLM or fuzzy matching**: A company is resolved strictly via its current persisted `SectorTemplateAssignment`, or via an exact case-insensitive match against explicit curated classification keys (`Company.sector` / `Company.industry`). Ambiguous, missing, or unrecognized classifications return an explicit `unresolved` status (and HTTP `422` on strict endpoints) rather than silently choosing a default.
- **Unavailable vs. inapplicable**: Metrics absent from T09/T11/T12 remain explicitly `unavailable` (never coerced to `0` or substituted). Metrics marked inapplicable by the template always report `inapplicable` and are never flagged as missing or failed.
- **T10 Quality Gating**: Period-level `ValidationResult` rows from `fin_quality.v1` are inspected. Failed `PRV_RETRIEVAL_STATUS` or `PRV_LICENSING_STATUS` (`error`) blocks all statement-backed metrics; failed `FIN_IS_*`, `FIN_BS_*`, or `FIN_CF_*` checks block their respective statement domains (`blocked_by_quality`).
- **Suitability vs. Data Readiness**: Valuation suitability (`primary`, `eligible`, `secondary`, `limited`, `unsuitable`) and data readiness (`data_available`, `insufficient_data`, `blocked_by_quality`, `unsuitable`) are evaluated separately. A supported method is never reported as ready if required inputs are missing or blocked by failed quality checks.

## Audit History

- Assignments are persisted in `sector_template_assignments` (`SectorTemplateAssignment`) with `previous_template_id`, `template_definition_version`, `assignment_reason`, `effective_date`, `assigned_by`, `assignment_source`, `is_current`, and `changed_at`.
- Reassignments mark prior rows `is_current = False` and append a new row, preserving complete historical auditability.

## Known Limitations and Deferred Work

- Valuation calculations (DCF, Residual Income, DDM, multiples) are deferred to T15.
- Lender-specific regulatory and asset-quality metrics (e.g., `gross_npa`, `net_npa`, `capital_adequacy_ratio`) remain `unavailable` until corresponding T09/xbrl/filing line items are ingested.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.

## Post-Implementation Review & Remediation

A post-implementation review against T14 requirements identified and resolved the following gaps:

1. **Template Definition Immutability (High — Remediated)**: Added `template_revision` and `template_snapshot_json` to `SectorTemplateAssignment` (`0012_sector_template_immutability`), pinning the exact serialized template definition at assignment time so later catalogue edits cannot silently alter historical assignments or historical `as_of_date` evaluations.
2. **Current Assignment Uniqueness & Backdated/Historical Resolution (High — Remediated)**:
   - Added partial unique index `uq_sector_template_assignments_one_current` on `(company_id)` where `is_current` is true (`sqlite_where=is_current = 1`, `postgresql_where=is_current IS TRUE`).
   - Backdated assignments with `effective_date < current.effective_date` are explicitly rejected (`422`) to preserve a linear, unambiguous `previous_template_id` audit chain; same-effective-date reassignments are allowed and ordered by `(effective_date DESC, changed_at DESC, created_at DESC)`.
   - Added `as_of_date` query support on `/assignment` and `/suitability`; querying an `as_of_date` earlier than a company's earliest persisted assignment returns `unresolved`.
3. **Three-Tier Required Metric Semantics & Classification Preservation (Medium — Remediated)**:
   - `MetricApplicabilityRead` now exposes `required_inputs` and `missing_inputs` per metric calculation, separating template applicability (`required` / `optional` / `inapplicable`), metric calculation inputs, and valuation-method readiness.
   - `CompanySuitabilityReportRead` now preserves original `company_sector` and `company_industry` values alongside `template_revision` and `as_of_date`.
