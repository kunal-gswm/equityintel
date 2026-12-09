# ADR-0014: Investor-Principle Assessment Frameworks

Status: Accepted  
Date: 2026-12-09  
Task: T17 — Investor-principle assessment frameworks  
Prerequisites: T09 (Financials), T10 (Quality), T11 (Ratios), T12 (Growth), T14 (Sector Templates), T15 (Valuations), T16 (Risk Register)

---

## 1. Context and Non-Endorsement Principle

T17 provides structured, deterministic analytical checklists inspired by publicly known investment principles associated with Warren Buffett, Benjamin Graham, Peter Lynch, and Jamie Dimon's balance-sheet risk focus.

These checklists are **principle-inspired analytical frameworks**, not simulations of how any investor would judge a company, not endorsements, and not buy/sell recommendations. No overall composite investor score or company ranking is produced.

---

## 2. Framework Catalogue (`frameworks.v1`, Revision `1.0.0`)

Every criterion outputs exactly one status (`pass`, `concern`, `fail`, `insufficient`) when applicable to the resolved T14 template. Criteria inapplicable to the company's template are excluded from applicable criterion results and recorded explicitly in `not_applicable_criteria_json`.

### A. `buffett_inspired` (Quality & Durability)
- `BUF_PROFITABILITY_CONSISTENCY` (`all`): T11 `operating_profit_margin` (`>= 15%` `pass`, `>= 8%` `concern`, `< 8%` `fail`; for Lenders without `operating_profit_margin`, uses `net_profit_margin`: `>= 15%` `pass`, `>= 8%` `concern`, `< 8%` `fail`).
- `BUF_ROE_AND_CAPITAL_EFFICIENCY` (`all`): T11 `roe` (`>= 15%` `pass`, `>= 10%` `concern`, `< 10%` `fail`), plus `roce` (`>= 15%` `pass`, `>= 10%` `concern`, `< 10%` `fail`) for `non_financial_operating_company`.
- `BUF_DEBT_AND_INTEREST_COVERAGE` (`non_financial_operating_company`): T11 `debt_to_equity` (`<= 0.5` `pass`, `<= 1.0` `concern`, `> 1.0` or `< 0` `fail`) and `interest_coverage` (`>= 5.0` `pass`, `>= 2.5` `concern`, `< 2.5` `fail`).
- `BUF_OCF_AND_EARNINGS_QUALITY` (`non_financial_operating_company`): T09 `operating_cash_flow` & `profit_after_tax` (`OCF > 0` and `OCF >= PAT` `pass`; `OCF > 0` and `OCF < PAT` `concern`; `OCF <= 0` `fail`).
- `BUF_RESILIENCE_AND_GROWTH` (`all`): T12 `revenue_growth` & `net_profit_growth` (`>= 5%` `pass`, `>= 0%` `concern`, `< 0%` `fail`).

### B. `graham_inspired` (Financial Strength & Margin of Safety)
- `GRH_FINANCIAL_STRENGTH_LIQUIDITY` (`non_financial_operating_company`): T11 `current_ratio` (`>= 2.0` `pass`, `>= 1.25` `concern`, `< 1.25` `fail`) and `debt_to_equity` (`<= 1.0` `pass`, `<= 1.5` `concern`, `> 1.5` or `< 0` `fail`).
- `GRH_EARNINGS_CONSISTENCY` (`all`): Positive `profit_after_tax` across up to 3 most recent T10-validated (`fin_quality.v1` `income_statement` rules complete and without `severity="error"` failure) eligible annual periods of the selected reporting basis (requires `>= 2` validated annual periods: all positive `pass`, 1 non-positive `concern`, `>= 2` non-positive `fail`; `< 2` validated periods $\rightarrow$ `insufficient`).
- `GRH_VALUATION_MULTIPLES` (`all`): Latest T15 `pe` (`0 < pe <= 15.0` `pass`, `<= 25.0` `concern`, `> 25.0` `fail`) and `pb` (`0 < pb <= 1.5` `pass`, `<= 3.0` `concern`, `> 3.0` `fail`; Lender uses `pb` only since `pe` is `secondary`). Consistent non-positive multiple policy: `pe <= 0` or `pb <= 0` $\rightarrow$ `fail` (not meaningful for conservative multiple discipline). Missing/unsuitable/not-calculable $\rightarrow$ `insufficient`.
- `GRH_MARGIN_OF_SAFETY` (`all`): Requires an unambiguous security selection (explicit `security_id` or a single active `EQUITY` listing via `_resolve_security()`; if multiple active equity listings exist and `security_id` is omitted, returns `insufficient` rather than falling back across securities). Compares T15 intrinsic value per share (`fcff_dcf` for Operating, `residual_income` for Lender) against the unadjusted `MarketObservation.close` for the valuation run's exact `security_id` and `price_date` (or `<= valuation_date` when `price_date` is null on DCF/RI runs; never uses a later price observation between `valuation_date`/`price_date` and `assessment_date`). `MOS = (intrinsic - price) / intrinsic`: `>= 30%` `pass`, `> 0%` `concern`, `<= 0%` `fail`. Missing intrinsic value, missing/ambiguous security alignment, or missing aligned price $\rightarrow$ `insufficient`.

### C. `lynch_inspired` (Growth & GARP Discipline)
- `LYN_REVENUE_AND_EARNINGS_GROWTH` (`all`): T12 `revenue_growth` & `eps_growth` (or `net_profit_growth`): both `>= 15%` `pass`, both `>= 5%` `concern`, either `< 5%` `fail`.
- `LYN_GROWTH_CONSISTENCY` (`all`): Across `>= 2` eligible `annual_yoy` T12 `net_profit_growth` comparisons (same reporting basis, with both current and comparison periods temporally eligible on or before `assessment_date`, ordered newest first): all positive `pass`, mixed `concern`, deteriorating/all negative `fail`; `< 2` comparisons $\rightarrow$ `insufficient`.
- `LYN_DEBT_VS_PERFORMANCE` (`non_financial_operating_company`): T11 `debt_to_equity` (`<= 0.8` `pass`, `<= 1.5` `concern`, `> 1.5` or `< 0` `fail`).
- `LYN_PEG_DISCIPLINE` (`all`): `PEG = T15 pe / T12 eps_growth` when `pe > 0` and `eps_growth > 0`: `<= 1.0` `pass`, `<= 1.5` `concern`, `> 1.5` `fail`; `pe <= 0` or `eps_growth <= 0` $\rightarrow$ `fail` (consistent non-positive policy, never produces a negative PEG pass); missing inputs $\rightarrow$ `insufficient`.

### D. `dimon_inspired_risk` (Fortress Balance Sheet & Risk Lens)
- `DIM_LIQUIDITY_AND_FUNDING` (`all`): Reuses T16 `RISK_LIQ_WORKING_CAPITAL_PRESSURE` (Operating) or `RISK_LIQ_LENDER_FUNDING_AND_ROA` (Lender) (`low/low` `pass`, `medium` `concern`, `high` `fail`, `missing_evidence`/`unable_to_assess`/no T16 run $\rightarrow$ `insufficient`).
- `DIM_CREDIT_AND_CAPITAL_FORTRESS` (`lender_nbfc`): Reuses T16 `RISK_CRD_ASSET_QUALITY_NPA` and `RISK_CRD_CAPITAL_ADEQUACY` (both `low/low` `pass`, either `medium` `concern`, either `high` `fail`, missing/unable $\rightarrow$ `insufficient`).
- `DIM_LEVERAGE_AND_COVERAGE` (`non_financial_operating_company`): Reuses T16 `RISK_FIN_HIGH_LEVERAGE` and `RISK_FIN_LOW_INTEREST_COVERAGE` (both `low/low` `pass`, either `medium` `concern`, either `high` `fail`, missing/unable $\rightarrow$ `insufficient`).
- `DIM_GOVERNANCE_AND_DISCLOSURE` (`all`): Reuses T16 `RISK_GOV_DISCLOSURE_AND_QUALITY` and `RISK_GOV_CONCENTRATION_AND_RELATED_PARTY` (missing/unable $\rightarrow$ `insufficient`, `high` $\rightarrow$ `fail`, `medium` $\rightarrow$ `concern`, both `low` $\rightarrow$ `pass`).
- `DIM_MACRO_AND_STRESS_RESILIENCE` (`all`): Reuses T16 `RISK_MAC_RATE_FX_COMMODITY` and `stress_results_json` (missing macro or no stress results $\rightarrow$ `insufficient`, `high` macro $\rightarrow$ `fail`, `medium` macro $\rightarrow$ `concern`, `low` macro with calculated stress $\rightarrow$ `pass`).

---

## 3. T10 Quality Gating, Missing Data, and Auditability

- Missing evidence never produces `pass`; it returns `insufficient`.
- Failed or incomplete T10 `fin_quality.v1` coverage for a criterion's financial domain prevents `pass` and returns `insufficient` with the missing/failed T10 rules recorded.
- Assessments are persisted in append-only `framework_assessment_runs` (`FrameworkAssessmentRun`) and `framework_criterion_results` (`FrameworkCriterionResult`) with `catalogue_version`, `catalogue_snapshot_json` (storing full selected framework metadata, criterion definitions, evaluation logic, and complete machine-readable `CRITERION_THRESHOLDS`—including pass/concern/fail boundaries, inclusive/exclusive semantics, negative/zero handling, required observation counts, combination rules, insufficient-data conditions, and sector variants—plus `template_id`/`template_revision`, remaining immutable after persistence), `template_id`, `template_revision`, and full evidence/provenance references.
- Periods with unknown `published_at` fall back to `period_end <= assessment_date` only with an explicit limitation recorded in `limitations_json`.

---

## 4. Known Limitations

- Thresholds are transparent, deterministic analytical heuristics rather than universal investment rules.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
