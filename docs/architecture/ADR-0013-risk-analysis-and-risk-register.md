# ADR-0013: Risk Analysis and Risk Register

Status: Accepted  
Date: 2026-12-09  
Task: T16 — Risk Analysis and Risk Register  
Prerequisites: T05 (Securities), T06 (Provenance), T07/T08 (Market Data & Corporate Actions), T09 (Financials), T10 (Quality), T11 (Ratios), T12 (Growth), T13 (Technicals), T14 (Sector Templates)

---

## 1. Context and Design Principles

EQUITYINTEL requires a deterministic, evidence-linked company risk assessment engine and persistent risk register. Risks cannot be compressed into an unexplained composite numeric score: **likelihood** (`low`, `medium`, `high`, `unknown`) and **impact** (`low`, `medium`, `high`, `unknown`) must remain separate, and missing evidence must never be interpreted as the absence of risk.

---

## 2. Sector-Aware Risk Rule Catalogue (`risk_register.v1`)

All rules are centralized in `backend/app/risks/catalogue.py` across seven categories (`financial`, `business`, `market`, `governance`, `liquidity`, `credit`, `macro`) and gated by T14 template resolution (`non_financial_operating_company` vs. `lender_nbfc`):

### Non-Financial Operating Company Rules (`not_applicable` for Lenders)
- `RISK_FIN_HIGH_LEVERAGE` (`financial`): `debt_to_equity` (`> 2.0` $\rightarrow$ `high/high`, `> 1.0` $\rightarrow$ `medium/medium`, `<= 1.0` $\rightarrow$ `low/low`).
- `RISK_FIN_LOW_INTEREST_COVERAGE` (`financial`): `interest_coverage` (`< 1.5` or `ebit <= 0` with `finance_costs > 0` $\rightarrow$ `high/high`, `< 3.0` $\rightarrow$ `medium/medium`, `>= 3.0` $\rightarrow$ `low/low`).
- `RISK_FIN_CASH_FLOW_WEAKNESS` (`financial`): `operating_cash_flow` / `free_cash_flow` (`OCF <= 0` $\rightarrow$ `high/high`, `OCF > 0` and `FCF < 0` $\rightarrow$ `medium/medium`, else `low/low`).
- `RISK_LIQ_WORKING_CAPITAL_PRESSURE` (`liquidity`): `current_ratio` (`< 1.0` $\rightarrow$ `high/high`, `< 1.25` $\rightarrow$ `medium/medium`, `>= 1.25` $\rightarrow$ `low/low`).
- `RISK_BUS_REVENUE_AND_EARNINGS_DECLINE` (`business`): T12 `revenue_growth` and `net_profit_growth` (both `< 0%` $\rightarrow$ `high/high`, either `< -10%` $\rightarrow$ `medium/medium`, else `low/low`).
- `RISK_BUS_MARGIN_COMPRESSION` (`business`): `operating_profit_margin` (`< 0%` $\rightarrow$ `high/high`, `< 5%` $\rightarrow$ `medium/medium`, `>= 5%` $\rightarrow$ `low/low`).

### Lender / NBFC Rules (`not_applicable` for Operating Companies)
- `RISK_CRD_ASSET_QUALITY_NPA` (`credit`): `gross_npa` and `net_npa` (`GNPA >= 5%` or `NNPA >= 2%` $\rightarrow$ `high/high`; `GNPA >= 2.5%` or `NNPA >= 1%` $\rightarrow$ `medium/medium`; else `low/low`).
- `RISK_CRD_CAPITAL_ADEQUACY` (`credit`): `capital_adequacy_ratio` (`< 12%` $\rightarrow$ `high/high`, `< 15%` $\rightarrow$ `medium/medium`, `>= 15%` $\rightarrow$ `low/low`).
- `RISK_CRD_PROVISION_COVERAGE` (`credit`): `provision_coverage_ratio` (`< 50%` $\rightarrow$ `high/high`, `< 70%` $\rightarrow$ `medium/medium`, `>= 70%` $\rightarrow$ `low/low`).
- `RISK_LIQ_LENDER_FUNDING_AND_ROA` (`liquidity`): `roa` (and `deposit_growth` / `loan_book_growth` where available; `ROA < 0.5%` $\rightarrow$ `high/high`, `< 1.0%` $\rightarrow$ `medium/medium`, `>= 1.0%` $\rightarrow$ `low/low`).

### Cross-Sector Rules (`all`)
- `RISK_MKT_DRAWDOWN_AND_VOLATILITY` (`market`): Peak-to-trough max drawdown over up to 252 `split_bonus_adjusted` (or `unadjusted` fallback, recorded) daily closes $\le$ `assessment_date` (minimum 20 observations): `>= 30%` $\rightarrow$ `high/high`, `>= 15%` $\rightarrow$ `medium/medium`, `< 15%` $\rightarrow$ `low/low`.
- `RISK_GOV_DISCLOSURE_AND_QUALITY` (`governance`): T10 `fin_quality.v1` period results + T06 licensing + publication date (`failed` `error` or `prohibited` source $\rightarrow$ `high/high`; `unknown`/`restricted` licensing or missing `published_at` $\rightarrow$ `medium/medium`; else `low/low`).
- `RISK_GOV_CONCENTRATION_AND_RELATED_PARTY` (`governance`): Requires explicit analyst-supplied findings (`analyst_assumption`); absent findings remain `missing_evidence` with `unknown/unknown`.
- `RISK_MAC_RATE_FX_COMMODITY` (`macro`): Requires explicit analyst-supplied macro exposure assumptions; absent assumptions remain `missing_evidence` with `unknown/unknown`.

---

## 3. Evidence, T10 Quality Gating, and Assessment Statuses

Each `RiskRegisterEntry` distinguishes four `assessment_status` values:
- `assessed`: Applicable to the resolved template, required inputs are available, and T10 quality gates for that domain pass.
- `missing_evidence`: Applicable to the resolved template, but required financial/market inputs or analyst assumptions are missing or `NULL` (never treated as zero risk).
- `unable_to_assess`: Applicable to the resolved template, but T10 `fin_quality.v1` failed with `severity = 'error'` on the rule's provenance or statement domain (`PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_IS_*`, `FIN_BS_*`, `FIN_CF_*`).
- `not_applicable`: Excluded by the company's resolved T14 sector template (e.g., industrial leverage/working-capital rules for `lender_nbfc`, or NPA/CRAR rules for `non_financial_operating_company`).

Every evidence item explicitly tags `fact_type` (`reported_fact`, `calculated_metric`, or `analyst_assumption`), `unit`, `period_end` / `price_date`, and T06 `data_source_id` / `retrieval_id`.

---

## 4. Stress Testing (Separate from T15 Valuation)

Explicit, user-supplied `stress_assumptions` (`revenue_decline`, `operating_margin_compression`, `higher_borrowing_costs`, `increased_credit_losses`, `reduced_liquidity`) are evaluated deterministically using `Decimal` against the latest eligible period's base values without inventing default stress percentages and without altering T15 `ValuationRun` records. Missing base metrics or T10-blocked domains return `missing_evidence` or `unable_to_assess`.

---

## 5. Persistence & Auditability

- `risk_assessment_runs` (`RiskAssessmentRun`) and `risk_register_entries` (`RiskRegisterEntry`) are append-only: re-running an assessment creates a new `RiskAssessmentRun` and preserves prior runs.
- `UniqueConstraint("assessment_run_id", "rule_id")` prevents duplicate risks from the same underlying evidence within a run.

---

## 6. Known Limitations and Unresolved Decisions

- Governance concentration/related-party issues and macro exposures are not automatically extracted from unstructured filings (no AI/LLM); they rely on explicit analyst inputs until structured disclosures are ingested.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.

---

## Post-Implementation Correctness Remediation

1. **T10 Validation Completeness**: `assess_company_risks()` now verifies that every required `fin_quality.v1` rule for a rule's `quality_domain` (and for `RISK_GOV_DISCLOSURE_AND_QUALITY` and stress assumptions) has a matching scoped `ValidationResult` row (`rule_set_id == 'fin_quality.v1'`, `entity_type == 'financial_period'`, `entity_id == period.id`, `financial_period_id == period.id`, `company_id == period.company_id`). Missing coverage returns `unable_to_assess` (never `assessed` or low risk).
2. **Canonical T11 Ratio Reuse**: `RISK_FIN_HIGH_LEVERAGE` (`debt_to_equity`), `RISK_FIN_LOW_INTEREST_COVERAGE` (`interest_coverage`), `RISK_LIQ_WORKING_CAPITAL_PRESSURE` (`current_ratio`), `RISK_BUS_MARGIN_COMPRESSION` (`operating_profit_margin`), and `RISK_LIQ_LENDER_FUNDING_AND_ROA` (`roa`) now strictly consume persisted T11 `RatioResult` records (preserving `ratio_id`, `calculation_method`, `value`, and `unit`) and return `missing_evidence` when unavailable rather than falling back to raw line items.
3. **Governance Coverage Precedence**: `RISK_GOV_DISCLOSURE_AND_QUALITY` checks required T10 coverage *before* evaluating T10 error failures or prohibited licensing, returning `unable_to_assess` (`unknown/unknown`) when coverage is incomplete while preserving any known failures in `evidence_json`, `explanation`, and `validation_refs_json`.
