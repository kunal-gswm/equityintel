# T28 — Universal Stock-to-Report Coverage & Validation Report

**Baseline HEAD:** `636e98b146714b7fd154867cd9139f744bf75ab9`

## Phase A — Full Workflow Audit

### 1. Pipeline Trace & Blocker Classification

| Stage | Module / Endpoint | Current State | Blocker Classification |
| :--- | :--- | :--- | :--- |
| Security Search | `GET /api/v1/securities/search` | Searches `2,644` NSE securities (`2,641` companies) by symbol, name, BSE code, ISIN, and historical symbols independent of onboarding status. | None |
| Company & Security Identity | `GET /api/v1/securities/{security_id}` | Resolves `Security` → `IsinIssuer` → `Company`. | None |
| Company Classification | `GET/POST /api/v1/securities/companies/{id}/classification` | Tracks sector, industry, provenance, review status (`pending`, `awaiting_review`, `verified`, `ambiguous`, `unsupported`). | **Missing data source / Review requirement:** `EQUITY_L.csv` contains no sector/industry; live NSE/BSE bulk sector APIs return `HTTP 403`. `2,637` NSE companies remain `classification_pending`. |
| Sector Template Assignment | `GET/POST /api/v1/sector-templates/...` | Supports `non_financial_operating_company` and `lender_nbfc` via exact matching and analyst-reviewed assignment. | **Unsupported valuation / classification:** Companies outside these two templates remain unassigned (`unsupported_classification`). |
| Research Profile & Data Coverage | Missing unified profile endpoint | Frontend displays classification/onboarding status, but lacks a unified company data-coverage summary (periods, market bars, ratios, valuations, expected report outcome). | **Missing implementation (addressed in T28 Phase B/F).** |
| Financial Statements & Quality | `financials/`, `quality/` | Supports standalone & consolidated periods, units, provenance, and `fin_quality.v1`. | **Missing company data:** Only T22 pilot companies (`INFY`, `IREDA`) have ingested financial statements in `equityintel.db`. |
| Market Data & Corporate Actions | `market_data/`, `corporate_actions/` | Supports unadjusted & split/bonus/dividend-adjusted OHLCV bars. | **Missing company data:** Only `INFY` and `IREDA` (`1,458` total bars) have ingested market observations in `equityintel.db`. |
| Ratios, Growth, Technicals | `ratios/`, `growth/`, `technicals/` | Quality-gated `Decimal` calculations (`ratios.v1`, `growth.v1`, `technicals.v1`). | **Missing company data** for non-pilot companies. |
| Valuations | `valuations/` | Stage-1 P/E, P/B, FCFF DCF, Residual Income with strict `insufficient_data` gating. | **Missing company data:** `INFY` lacks `weighted_average_diluted_shares`; `IREDA` lacks `closing_diluted_shares`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`. |
| Report Generation & PDF | `POST /api/v1/reports/companies/{id}/generate`, `GET /api/v1/reports/{id}/pdf` | Generates 8-section reports (`COMPLETE` or `PARTIAL`) for research-ready companies; blocks `422` when classification/template gates fail; exports deterministic ReportLab PDFs. | None (legitimate gating). |

### 2. Sector Template Input & Calculation Matrix

| Template ID | Accepted Classifications | Primary / Eligible Valuation Methods | Key Required Inputs | Missing-Data Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `non_financial_operating_company` | `non_financial_operating_company`, `manufacturing`, `industrials`, `consumer_goods`, `information_technology`, `healthcare`, `utilities`, `materials`, `telecom` | P/E (`primary`), FCFF DCF (`primary`), P/B (`secondary`), Residual Income (`secondary`) | `revenue_from_operations`, `ebit`, `profit_after_tax`, `operating_cash_flow`, `total_assets`, `total_equity`, `total_debt`, `roe`, `roa`, `debt_to_equity`, `eps`; `weighted_average_diluted_shares` (P/E), `closing_diluted_shares` (P/B, DCF, RI) | Partial report generated if template gate passes; blocked valuation returns `insufficient_data` without fabricating inputs. |
| `lender_nbfc` | `lender_nbfc`, `banking`, `banks`, `nbfc`, `housing_finance`, `microfinance` | P/B (`primary`), Residual Income (`eligible`), P/E (`limited`) | `net_interest_income`, `profit_after_tax`, `total_assets`, `total_equity`, `roa`, `roe`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`, `eps`, `book_value_per_share`, `closing_diluted_shares` | Strict lender asset-quality gate: missing `gross_npa`, `net_npa`, `capital_adequacy_ratio`, or `closing_diluted_shares` blocks P/B & RI as `insufficient_data`. |

---

## Phase G — Automated 9-Company End-to-End Matrix (`test_t28_nine_company_end_to_end_coverage_matrix`)

Executed against isolated SQLite (`backend/tests/test_t28_universal_coverage.py`) across `Search → Identity Resolution → Research Profile → Classification Gate → Data Coverage → Metrics → Valuation → Report → PDF`:

| Company | Template | Outcome | Notes |
| :--- | :--- | :--- | :--- |
| `IREDA` | `lender_nbfc` | **COMPLETE** | Lender financials + NPA/CAR/closing shares + P/B valuation + PDF (`%PDF-`) |
| `INFY` | `non_financial_operating_company` | **COMPLETE** | Operating financials + diluted shares + P/E valuation + PDF (`%PDF-`) |
| `HDFCBANK` (NSE + BSE) | `lender_nbfc` | **COMPLETE** | Dual-exchange listing resolved to 1 issuer + P/B valuation + PDF (`%PDF-`) |
| `TCS` | `non_financial_operating_company` | **COMPLETE** | Operating financials + P/E valuation + PDF (`%PDF-`) |
| `IRFC` | `lender_nbfc` | **PARTIAL** | Classified & assigned; missing financials disclosed in `missing_data_json` + PDF (`%PDF-`) |
| `RVNL` | `non_financial_operating_company` | **PARTIAL** | Classified & assigned; missing financials disclosed in `missing_data_json` + PDF (`%PDF-`) |
| `TECHM` | `non_financial_operating_company` | **PARTIAL** | Missing `weighted_average_diluted_shares` → P/E `insufficient_data`, partial report + PDF (`%PDF-`) |
| `UNCLASS` | `unassigned` | **BLOCKED** | `classification_pending` → `research-profile` `blocked`, report `422` |
| `CONFLICTCO` | `unassigned` | **BLOCKED** | Ambiguous `Information Technology` + `NBFC` → `classification_awaiting_review`, report `422` |

Matrix totals: `COMPLETE: 4`, `PARTIAL: 3`, `BLOCKED: 2`, `FAILED: 0`.

---

## Phase H — Live Local SQLite Coverage (`GET /api/v1/securities/research-coverage-report`)

Measured directly against `backend/equityintel.db` (`2026-12-10`):

- **Total searchable companies:** `2,641`
- **Total searchable securities:** `2,644` (NSE `EQUITY_L.csv`)
- **Companies with resolved identity:** `2,641`
- **Classified companies:** `4` (`INFY`, `IREDA`, `IRFC`, `RVNL`)
- **Companies awaiting analyst review:** `0`
- **Companies with applicable template:** `4` (`2` `lender_nbfc`, `2` `non_financial_operating_company`)
- **Companies with financial data:** `2` (`INFY` consolidated FY24–FY25 SEC 6-K; `IREDA` standalone FY24–FY25 PIB)
- **Companies with market data:** `2` (`INFY`, `IREDA`, `729` TejHQ bars each)
- **Complete-report-eligible companies:** `0` (pilot filings lack diluted share counts and lender NPA/CAR fields, so Stage-1 valuations return `insufficient_data`)
- **Partial-report-eligible companies:** `4` (`INFY`, `IREDA`, `IRFC`, `RVNL`)
- **Legitimately blocked companies:** `2,637` (`classification_pending`)

---

## T28-R1-R1 — Complete Evidence Validation Closure (`2026-12-10`)

`_evaluate_company_readiness()` was hardened to close all remaining evidence-validation gaps:

1. **Complete Financial Provenance:** Requires registered `DataSource` (`licensing_status == "permitted"`), matching `SourceRetrieval` (`data_source_id == fin_src.id`, `retrieval_status == "succeeded"`), `RawPayload`, and consistent `NormalizedRecord` (`normalization_status == "normalized"`, matching `data_source_id`, `retrieval_id`, and `raw_payload_id`).
2. **Non-Null Publication Timestamps:** Requires non-null `published_at <= as_of_date` on both the selected `FinancialPeriod` and the qualifying `ValuationRun`.
3. **Reporting-Basis Compatibility:** Filters temporally eligible periods by `defn.supported_reporting_bases` (and optional `reporting_basis` query parameter) before selecting the latest period, preferring `defn.preferred_reporting_basis` (`consolidated`) when unspecified, and returning `incompatible_reporting_basis` if no compatible period exists.
4. **Complete `fin_quality.v1` Coverage:** Checks `quality_rules.REQUIRED_PERIOD_RULE_IDS` (`STR_PERIOD_DURATION`, `STR_LINE_ITEMS_PRESENT`, `FIN_IS_TOTAL_INCOME`, `FIN_IS_PROFIT_BEFORE_TAX`, `FIN_BS_ACCOUNTING_IDENTITY`, `FIN_CF_NET_CHANGE`, `PRV_LICENSING_STATUS`, `PRV_PUBLICATION_DATE`, `PRV_RETRIEVAL_STATUS`) scoped to `(rule_set_id, entity_type='financial_period', entity_id, financial_period_id, company_id)`. Rejects missing rules, any error-severity non-passing rule, or any required rule with `failed` or `insufficient_data`.
5. **Full Valuation Compatibility:** Verifies `company_id`, `security_id`, `financial_period_id`, `template_id`, active `template_assignment_id`, suitable `method_id` (excluding `unsuitable` methods for the template), `status == "calculated"`, `valuation_date <= as_of_date` (<= 365 days), `published_at <= as_of_date`, and `price_date` (`<= valuation_date`, `<= as_of_date`, <= 10 days stale, and matching an unadjusted `MarketObservation` on `price_date`).
6. **Targeted Validation (`test_t28_r1_r1_complete_evidence_validation_gaps`):** Verifies all 14 gap scenarios across both `/research-profile` and `/research-coverage-report`.

---

## T28-R1-R2 — Active Assignment & Valuation Price-Policy Integrity (`2026-12-10`)

1. **Mandatory Active Template Assignment:** `_evaluate_company_readiness()` now requires exactly one current `SectorTemplateAssignment` (`is_current == True`) matching `template_id` (`missing_template_assignment`, `ambiguous_template_assignment`, or `mismatched_template_assignment` -> `blocked`), and requires `ValuationRun.template_assignment_id == active_assignment.id` (`incompatible_valuation_template_or_method` -> `partial_eligible`). `get_research_coverage_report()` now increments `legitimately_blocked_companies` when `_evaluate_company_readiness()` returns `"blocked"`.
2. **Valuation Price-Policy Integrity:** `_evaluate_company_readiness()` now requires `ValuationRun.adjustment_policy == "unadjusted"` alongside matching `price_date` against an unadjusted `MarketObservation` within the 10-day freshness window (`incompatible_valuation_adjustment_policy` -> `partial_eligible`).
3. **Focused Tests (`test_t28_r1_r2_assignment_and_valuation_price_policy`):** Covers missing active assignment, wrong-template assignment, stale/different valuation assignment, `split_bonus_adjusted` valuation, `total_return_adjusted` valuation, and valid active assignment + unadjusted valuation across both `/research-profile` and `/research-coverage-report` aggregate counts.
4. **Live Database Coverage (`backend/equityintel.db`, `as_of_date=2026-12-10`):**
   - **Total searchable companies / securities:** `2,641` / `2,644`
   - **Complete-report-eligible:** `0`
   - **Partial-report-eligible:** `2` (`IRFC`, `RVNL` — have active `SectorTemplateAssignment`s)
   - **Legitimately blocked:** `2,639` (`2,637` `classification_pending` + `2` legacy pilot companies without a persisted `SectorTemplateAssignment`)


---

## T28-R1 — Evidence-Based Readiness & Live Source Audit (`2026-12-10`)

### 1. Evidence-Based Readiness Rules (`_evaluate_company_readiness`)

Both `GET /api/v1/securities/companies/{company_id}/research-profile` and `GET /api/v1/securities/research-coverage-report` share `_evaluate_company_readiness()`, which classifies a company into `complete_eligible`, `partial_eligible`, or `blocked`:

1. **Classification & Template Gate:** Must resolve to a verified, supported `sector_template` with an active template assignment (`non_financial_operating_company` or `lender_nbfc`). Otherwise `blocked` (`classification_pending`, `classification_awaiting_review`, `unsupported_classification`, or `template_assignment_pending`).
2. **Complete-Report Eligibility (`complete_eligible`):** Requires all of:
   - An eligible latest financial period (`period_end <= as_of_date`, `published_at IS NOT NULL`, `published_at <= as_of_date`, matching the template's required reporting basis or accepted consolidated/standalone scope) with non-prohibited provenance (`source_licensing_status != "prohibited"`).
   - Required template financial line items present for that period.
   - Complete passing `fin_quality.v1` validation results (`error`-severity checks must pass; all required period checks present).
   - Persisted `ratios.v1` results for that period.
   - Security-scoped unadjusted market observations (`security_id` matched when selected) with the latest bar on or before `as_of_date` within the 10-day freshness window (`<= 10` calendar days stale).
   - At least one `calculated` valuation run matching `(company_id, security_id, financial_period_id)` with `valuation_date <= as_of_date` and `published_at IS NOT NULL` (`published_at <= as_of_date`).
3. **Partial-Report Eligibility (`partial_eligible`):** Assigned when the classification/template gate passes, but one or more evidence gates above are incomplete or missing.

### 2. Source Acquisition Audit (Live Probe on `2026-12-10`)

| Source | Endpoint / Artifact | HTTP / Access Result | Usable Scope & Policy Constraint |
| :--- | :--- | :--- | :--- |
| NSE Equity Master | `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv` | `200 OK` (`186,915` bytes) | Security master only (`2,644` NSE securities); contains no sector or industry column. |
| NSE Nifty 500 Index List | `https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv` | `200 OK` (`32,711` bytes) | Contains `Company Name,Industry,Symbol,Series,ISIN Code` under `restricted` NSE archive terms; `Industry` is macro-level (e.g. `Financial Services`) and cannot auto-assign `lender_nbfc` vs `non_financial_operating_company` without analyst review. |
| NSE Quote API | `https://www.nseindia.com/api/quote-equity?symbol=TCS` | `403 Access Denied` | Blocked without unauthorized scraping/cookie workarounds; not used. |
| BSE Scrip List API | `https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w?Group=&Scripcode=&industry=&segment=Equity&status=Active` | `403 Access Denied` | Blocked without unauthorized scraping/session workarounds; not used. |
| T22 Pilot Filings & TejHQ | SEC 6-K (`INFY`), PIB releases (`IREDA`), TejHQ OHLCV/actions (`INFY`, `IREDA`) | Already ingested | Only `INFY` and `IREDA` have ingested financial statements and market observations in `backend/equityintel.db`. |

### 3. Synthetic Fixture vs. Live Persisted Database Separation

- **Synthetic / Isolated SQLite Validation (`backend/tests/test_t28_universal_coverage.py`):**
  - `test_t28_nine_company_end_to_end_coverage_matrix`: `COMPLETE: 4`, `PARTIAL: 3`, `BLOCKED: 2`, `FAILED: 0` (uses synthetic seeded fixtures with explicit `as_of_date="2026-03-31"`).
  - `test_t28_r1_evidence_based_readiness_edge_cases`: verifies consistent `research-profile` vs `research-coverage-report` outcomes across valid complete, missing financial inputs, stale market observations, unrelated security market observations, unrelated calculated valuation runs, failed `fin_quality.v1` checks, future `published_at > as_of_date`, unclassified, ambiguous, and unsupported-sector cases.
- **Live Persisted Database (`backend/equityintel.db`, measured `2026-12-10` with `as_of_date=2026-12-10`):**
  - **Total searchable companies / securities:** `2,641` / `2,644`
  - **Classified / template-assigned companies:** `4` (`INFY`, `IREDA`, `IRFC`, `RVNL`)
  - **Companies with financial / market data:** `2` / `2` (`INFY`, `IREDA`)
  - **Complete-report-eligible companies:** `0` (`INFY` and `IREDA` lack complete Stage-1 valuation inputs and fresh market bars relative to `2026-12-10`)
  - **Partial-report-eligible companies:** `4` (`INFY`, `IREDA`, `IRFC`, `RVNL`)
  - **Legitimately blocked companies:** `2,637` (`classification_pending`)

---

## T28-R1-R1 — Complete Evidence Validation Closure (`2026-12-10`)

`_evaluate_company_readiness()` was hardened to close all remaining evidence-validation gaps:

1. **Complete Financial Provenance:** Requires registered `DataSource` (`licensing_status == "permitted"`), matching `SourceRetrieval` (`data_source_id == fin_src.id`, `retrieval_status == "succeeded"`), `RawPayload`, and consistent `NormalizedRecord` (`normalization_status == "normalized"`, matching `data_source_id`, `retrieval_id`, and `raw_payload_id`).
2. **Non-Null Publication Timestamps:** Requires non-null `published_at <= as_of_date` on both the selected `FinancialPeriod` and the qualifying `ValuationRun`.
3. **Reporting-Basis Compatibility:** Filters temporally eligible periods by `defn.supported_reporting_bases` (and optional `reporting_basis` query parameter) before selecting the latest period, preferring `defn.preferred_reporting_basis` (`consolidated`) when unspecified, and returning `incompatible_reporting_basis` if no compatible period exists.
4. **Complete `fin_quality.v1` Coverage:** Checks `quality_rules.REQUIRED_PERIOD_RULE_IDS` (`STR_PERIOD_DURATION`, `STR_LINE_ITEMS_PRESENT`, `FIN_IS_TOTAL_INCOME`, `FIN_IS_PROFIT_BEFORE_TAX`, `FIN_BS_ACCOUNTING_IDENTITY`, `FIN_CF_NET_CHANGE`, `PRV_LICENSING_STATUS`, `PRV_PUBLICATION_DATE`, `PRV_RETRIEVAL_STATUS`) scoped to `(rule_set_id, entity_type='financial_period', entity_id, financial_period_id, company_id)`. Rejects missing rules, any error-severity non-passing rule, or any required rule with `failed` or `insufficient_data`.
5. **Full Valuation Compatibility:** Verifies `company_id`, `security_id`, `financial_period_id`, `template_id`, active `template_assignment_id`, suitable `method_id` (excluding `unsuitable` methods for the template), `status == "calculated"`, `valuation_date <= as_of_date` (<= 365 days), `published_at <= as_of_date`, and `price_date` (`<= valuation_date`, `<= as_of_date`, <= 10 days stale, and matching an unadjusted `MarketObservation` on `price_date`).
6. **Targeted Validation (`test_t28_r1_r1_complete_evidence_validation_gaps`):** Verifies all 14 gap scenarios across both `/research-profile` and `/research-coverage-report`.

---

## T28-R1-R2 — Active Assignment & Valuation Price-Policy Integrity (`2026-12-10`)

1. **Mandatory Active Template Assignment:** `_evaluate_company_readiness()` now requires exactly one current `SectorTemplateAssignment` (`is_current == True`) matching `template_id` (`missing_template_assignment`, `ambiguous_template_assignment`, or `mismatched_template_assignment` -> `blocked`), and requires `ValuationRun.template_assignment_id == active_assignment.id` (`incompatible_valuation_template_or_method` -> `partial_eligible`). `get_research_coverage_report()` now increments `legitimately_blocked_companies` when `_evaluate_company_readiness()` returns `"blocked"`.
2. **Valuation Price-Policy Integrity:** `_evaluate_company_readiness()` now requires `ValuationRun.adjustment_policy == "unadjusted"` alongside matching `price_date` against an unadjusted `MarketObservation` within the 10-day freshness window (`incompatible_valuation_adjustment_policy` -> `partial_eligible`).
3. **Focused Tests (`test_t28_r1_r2_assignment_and_valuation_price_policy`):** Covers missing active assignment, wrong-template assignment, stale/different valuation assignment, `split_bonus_adjusted` valuation, `total_return_adjusted` valuation, and valid active assignment + unadjusted valuation across both `/research-profile` and `/research-coverage-report` aggregate counts.
4. **Live Database Coverage (`backend/equityintel.db`, `as_of_date=2026-12-10`):**
   - **Total searchable companies / securities:** `2,641` / `2,644`
   - **Complete-report-eligible:** `0`
   - **Partial-report-eligible:** `2` (`IRFC`, `RVNL` — have active `SectorTemplateAssignment`s)
   - **Legitimately blocked:** `2,639` (`2,637` `classification_pending` + `2` legacy pilot companies without a persisted `SectorTemplateAssignment`)



