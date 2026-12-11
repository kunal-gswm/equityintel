# T31 — Financial Disclosure Acquisition and Real-Data Research Completion

**Date:** 2026-12-11  
**Baseline commit:** `31df532c27f38157905db116444eb0f173fda92d`  
**Scope:** Real financial disclosure acquisition, deterministic normalization, provenance storage, quality/ratio/growth integration, and six-company validation (`IREDA`, `INFY`, `IRFC`, `RVNL`, `TCS`, `HDFCBANK`).

---

## 1. Evaluated Open-Source GitHub Repositories

Before building the acquisition module, the following four repositories were inspected via the GitHub API for maintenance status, code/data licensing, and suitability:

| Repository | License | Latest Push | Assessment & Decision |
|---|---|---|---|
| `dhananjaym182/india-xbrl-filings` | MIT | `2026-10-01` | Reference for NSE/BSE XBRL filing structure. Implemented a narrow, self-contained deterministic XBRL parser in `backend/app/financials/acquisition.py` rather than importing external scraping dependencies. |
| `RuchiTanmay/bseindia` | Apache-2.0 | `2026-04-23` | Inspected for BSE corporate filing endpoint patterns. Not imported as a runtime dependency. |
| `jugaad-py/jugaad-data` | None (`null` in GitHub metadata) | `2026-11-21` | Unlicensed repository; excluded from runtime dependency use. |
| `tejhq/tej-bazaar` | MIT (code only) | `2026-12-03` | Used previously only for T22 market-data fixture preparation; not used for financial statements. |

---

## 2. Permitted Source Providers and Acquisition Endpoints

All financial statement data was acquired from public, non-paywalled official exchange or regulatory APIs using standard HTTP `GET` requests (no HTTP 403 bypassing, no browser automation, no AI/LLM extraction):

1. **NSE Corporate Financial Results (XBRL)** (`source_type="exchange_filing"`, `licensing_status="permitted"`):
   - Index feeds:
     - `https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={symbol}` (`200 OK`)
     - `https://www.nseindia.com/api/corporates-financial-results?index=equities&period=Quarterly&symbol={symbol}&from_date=01-01-2024&to_date=31-12-2025` (`200 OK`)
   - Filing payloads: Official `.xml` XBRL documents hosted on `nsearchives.nseindia.com` / `nsearchives.nseindia.in`.
   - Supported taxonomies: `INDAS`, `NBFC_INDAS`, and `BANKING`.
2. **SEC EDGAR XBRL CompanyFacts** (`source_type="regulatory_filing"`, `licensing_status="permitted"`):
   - Endpoint: `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` (`200 OK`, public US SEC EDGAR API with compliant `User-Agent`).
   - Used for `HDFCBANK` (`CIK0001144967`, Form `20-F`) to supplement annual consolidated INR and `weighted_average_diluted_shares` disclosures.
3. **Official Company Investor Relations PDFs** (`source_type="company_filing"`, `licensing_status="permitted"`):
   - Deterministic `pypdf` text extraction (`extract_metrics_from_pdf_bytes()`) implemented for IR annual report PDFs (e.g., `IRFC` FY2024-25 Annual Report PDF `200 OK`).
   - Note: `https://www.tcs.com/investor-relations/financial-statements` returned `403`, so TCS was acquired exclusively via NSE XBRL (`200 OK`).

---

## 3. Implementation Summary

- **`backend/app/financials/acquisition.py`**:
  - `parse_nse_xbrl_document()`: Separates `FourD` annual (`350–380` days), `OneD` quarterly (`80–100` days), and `OneI` balance-sheet instant contexts; converts raw INR to `crores`, EPS to `per_share`, and NPA/CAR metrics to `percentage`; preserves standalone vs consolidated basis and `published_at` board-meeting approval dates; never fabricates missing or `N/A` items as `0`.
  - `parse_sec_edgar_companyfacts()`: Extracts Form `20-F` annual INR items (converted to `crores`), `eps` (`per_share`), and `weighted_average_diluted_shares` (`units`).
  - `extract_metrics_from_pdf_bytes()`: Deterministic `pypdf` table-line parser normalizing `millions` / `lakhs` / `crores` to `crores`.
  - `ingest_extracted_periods()`: Persists `SourceRetrieval`, `RawPayload` (SHA-256 checksum & raw bytes), `NormalizedRecord`, `FinancialPeriod`, and `FinancialLineItem` idempotently (keyed on `(company_id, reporting_basis, reporting_frequency, period_end)`), then executes T10 quality validation, T11 ratios, and T12 growth analytics.
  - `record_failed_retrieval()`: Records explicit `SourceRetrieval(status="failed")` provenance on upstream HTTP failures.
- **`backend/scripts/acquire_financial_disclosures.py`**:
  - CLI runner to acquire and ingest NSE XBRL and SEC EDGAR disclosures for `IRFC`, `RVNL`, `TCS`, and `HDFCBANK`.
  - Verified idempotent: re-running `--symbols IRFC RVNL --max-filings 2` produced `created_periods: 0, created_items: 0`.

---

## 4. Live SQLite Acquisition & Six-Company Validation Results (`as_of_date=2026-12-10`)

### 4.1 Acquisition Volume

- **IREDA**: Preserved existing T22 official PIB/filing pilot dataset (`2` annual periods, `0` quarterly, `729` market observations).
- **INFY**: Preserved existing T22 official SEC 20-F pilot dataset (`2` annual periods, `0` quarterly, `729` market observations).
- **IRFC**: Acquired `11` NSE XBRL files -> `14` periods (`2` annual, `9` quarterly persisted across bases), `242` line items.
- **RVNL**: Acquired `12` NSE XBRL files -> `18` periods (`2` annual, `12` quarterly persisted across bases), `288` line items.
- **TCS**: Acquired `12` NSE XBRL files -> `18` periods (`2` annual, `12` quarterly persisted across bases), `288` line items.
- **HDFCBANK**: Acquired `12` NSE XBRL files (`18` periods, `291` line items) + SEC EDGAR 20-F XBRL (`2` periods, `22` line items) -> `4` annual, `12` quarterly persisted across bases.

### 4.2 Six-Company Research & Report Outcomes

| Symbol | Workflow State | Readiness Outcome | Annual / Quarterly | Ratios / Growth | Market / Tech | Report & PDF (`as_of_date=2026-12-10`) |
|---|---|---|---|---|---|---|
| `IREDA` | `template_assignment_pending` | `blocked` | `2` / `0` | `16` / `9` | `729` / `8019` | Blocked in UI (legacy pilot company lacks persisted `SectorTemplateAssignment`) |
| `INFY` | `template_assignment_pending` | `blocked` | `2` / `0` | `16` / `9` | `729` / `8019` | Blocked in UI (legacy pilot company lacks persisted `SectorTemplateAssignment`) |
| `IRFC` | `research_ready` | `partial_eligible` | `2` / `9` | `224` / `234` | `731` / `8041` | Generated (`8` sections, `3` missing items, PDF `35,516` bytes, `%PDF-` valid) |
| `RVNL` | `research_ready` | `partial_eligible` | `2` / `12` | `288` / `306` | `731` / `8041` | Generated (`8` sections, `3` missing items, PDF `35,233` bytes, `%PDF-` valid) |
| `TCS` | `classification_pending` | `blocked` | `2` / `12` | `288` / `306` | `0` / `0` | Blocked in UI (awaiting analyst classification & assignment) |
| `HDFCBANK` | `classification_pending` | `blocked` | `4` / `12` | `320` / `324` | `0` / `0` | Blocked in UI (awaiting analyst classification & assignment) |

### 4.3 Live Database Coverage Metrics

```json
{
  "total_searchable_companies": 2641,
  "total_searchable_securities": 2644,
  "companies_with_resolved_identity": 2641,
  "classified_companies": 4,
  "awaiting_review_companies": 0,
  "companies_with_applicable_template": 4,
  "companies_with_financial_data": 6,
  "companies_with_market_data": 4,
  "complete_report_eligible_companies": 0,
  "partial_report_eligible_companies": 2,
  "legitimately_blocked_companies": 2639
}
```

---

## 5. Missing Fields and Unresolved Limitations

1. **Closing Diluted Shares & Valuation Runs**: NSE quarterly/annual financial results XBRL filings do not always report point-in-time `closing_diluted_shares`, and standalone/consolidated valuation runs (`T15`) are not automatically created during financial ingestion. Therefore `IRFC` and `RVNL` remain `partial_eligible` rather than `complete_eligible` until point-in-time share counts and valuation runs exist.
2. **Market Data for `TCS` and `HDFCBANK`**: Real financial statements are now ingested for both companies, while market-price series (`mkt=0`) remain unacquired for those two symbols in `equityintel.db`.
3. **Classification Governance Preserved**: Per T26/T27/T28/T29 rules, `TCS` and `HDFCBANK` were not auto-classified or auto-assigned, and `IREDA`/`INFY` legacy records were not altered without explicit analyst onboarding.
4. **TCS IR Website**: `tcs.com` returned HTTP `403`; bypassed nothing and sourced TCS disclosures from permitted NSE XBRL filings instead.
