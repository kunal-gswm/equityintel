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

