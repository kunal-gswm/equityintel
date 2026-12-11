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

## 2. Source Providers, Classifications, and Licensing Terms

All financial statement data was acquired from public, non-paywalled official exchange or regulatory endpoints using standard HTTP `GET` requests (no HTTP 403 bypassing, no browser automation, no AI/LLM extraction). **Public HTTP reachability (`200 OK`) is not treated as permission for automated bulk collection or redistribution.**

1. **NSE Corporate Financial Results (XBRL)** (`source_type="EXCHANGE_FILING"`, `licensing_status="restricted"`):
   - Index feeds:
     - `https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={symbol}` (`200 OK`)
     - `https://www.nseindia.com/api/corporates-financial-results?index=equities&period=Quarterly&symbol={symbol}&from_date=01-01-2024&to_date=31-12-2025` (`200 OK`)
   - Filing payloads: Official `.xml` XBRL documents hosted on `nsearchives.nseindia.com` / `nsearchives.nseindia.in`.
   - Terms: Redistribution and automated bulk collection are restricted without exchange license. Automated NSE XBRL downloading is **disabled by default** in `acquire_nse_xbrl_for_symbol()` (`PermissionError` unless `authorized=True` is explicitly supplied with documented permission) and in `scripts/acquire_financial_disclosures.py` (`--authorized-nse` required). Analyst-supplied official XBRL files can be imported via `import_local_xbrl_filing()` / `--import-local-xbrl <path>`. Raw NSE XBRL XML files are **not committed to Git**.
   - Supported taxonomies: `INDAS`, `NBFC_INDAS`, and `BANKING`.
2. **SEC EDGAR XBRL CompanyFacts** (`source_type="REGULATORY_FILING"`, `licensing_status="permitted"`):
   - Endpoint: `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` (`200 OK`, public US SEC EDGAR API with compliant `User-Agent`).
   - Added `REGULATORY_FILING` to `data_sources.source_type` via migration `0018_regulatory_filing_source_type.py` so SEC regulatory filings remain cleanly separated from exchange filings.
   - Used for `HDFCBANK` (`CIK0001144967`, Form `20-F`) to supplement annual consolidated INR, `eps`, and `weighted_average_diluted_shares` (`us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding` only). Ordinary common shares (`dei:EntityCommonStockSharesOutstanding`, `us-gaap:CommonStockSharesOutstanding`) are **not** mapped to `closing_diluted_shares` and are omitted from normalized data because no genuine diluted closing-share metric is disclosed in the CompanyFacts payload.
3. **Official Company Investor Relations PDFs** (`source_type="COMPANY_FILING"`, `licensing_status="unknown"` unless issuer terms explicitly state rights):
   - Added `COMPANY_FILING` to `data_sources.source_type` via migration `0019_company_filing_source_type.py` so issuer IR documents are distinct from exchange filings.
   - Column-aware `pypdf` table parser (`extract_metrics_from_pdf_bytes()`) validated via reconciliation manifest against `IRFC` FY2024-25 Annual Report PDF (`200 OK`, `5,343,831` bytes, `sha256: d07a9016b352b9d2c8bd10db41038a2afb0f2df61b90cc1baf552d6fb8eb4a06`).
   - Note: `https://www.tcs.com/investor-relations/financial-statements` returned `403`, so no automated retrieval is attempted against `tcs.com`.

---

## 3. Implementation Summary

- **`backend/app/financials/acquisition.py`**:
  - `parse_nse_xbrl_document()`: **Structural context discovery** (no hardcoded `FourD`/`OneD`/`OneI` IDs); separates non-dimensional primary-statement contexts from dimensional sub-schedule contexts (`explicitMember`/`typedMember`); classifies duration periods from dates (`annual` 350–380 days, `half_yearly` 170–195 days, `quarterly` 80–105 days) and merges non-dimensional instant contexts by `instant_date`; never silently defaults an unknown or conflicting reporting basis to `standalone` (raises `ValueError`); flags unmatched durations in `ExtractedPeriod.warnings`.
  - `parse_sec_edgar_companyfacts()`: Multi-taxonomy Form `20-F` parser supporting `us-gaap` and `ifrs-full`; maps `weighted_average_diluted_shares` strictly from genuine diluted concepts (`us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding`, `ifrs-full:DilutedWeightedAverageShares`); never maps ordinary shares (`dei:EntityCommonStockSharesOutstanding`, `us-gaap:CommonStockSharesOutstanding`) to `closing_diluted_shares`; normalizes `INR` and `shares` to `crores` and `INR/shares` to `per_share`.
  - `extract_metrics_from_pdf_bytes()`: Column-aware `pypdf` parser detecting table header dates (`As at ...`, `Year Ended ...`), ignoring `Notes` columns by selecting trailing `K` value tokens, selecting the exact column matching `period_end`, matching rolled-up Ind AS labels (leaving `other_income` absent when no rolled-up total is printed, never substituting sub-line `(II) Other Income`), handling parenthetical text descriptors in `profit_after_tax` labels without swallowing negative numbers like `(1,250.50)`, and returning warnings with no extracted values when headers cannot be reliably mapped.
  - `encode_raw_payload()` / `decode_raw_payload()`: Lossless `RawPayload` preservation storing binary/non-UTF-8 payloads (such as PDFs) as ASCII base64 with a `;base64` `content_type` marker so original bytes and SHA-256 checksums reconstruct byte-for-byte.
  - `ingest_extracted_periods()`, `import_local_xbrl_filing()`, `register_company_ir_source()`, and `record_failed_retrieval()`: Provenance-backed ingestion with `COMPANY_FILING` registration for issuer IR PDFs and manual import for analyst-supplied local XBRL files.
- **`backend/scripts/acquire_financial_disclosures.py`**:
  - Fails closed with exit code `1` for automated NSE XBRL acquisition unless `--authorized-nse` is explicitly passed; supports `--sec-only` and `--import-local-xbrl <path>`.
- **`backend/scripts/t31_reconciliation_manifest.json` & `backend/scripts/verify_t31_real_filings.py`**:
  - Metadata-only reconciliation manifest asserting exact SHA-256 checksums, periods, bases, required metric values/units, and `must_be_absent` keys (`closing_diluted_shares` for HDFC Bank SEC EDGAR; `other_income` for IRFC AR PDF). Exits non-zero on any mismatch. Does not perform automated NSE downloading (accepts optional `--local-xbrl <path>`).

---

## 4. T31-R1 Real-Filing Verification & Reconciled Samples

| Source / Symbol | Document (SHA-256 prefix) | Period / Basis | Reconciled Extracted Sample |
|---|---|---|---|
| `IRFC` (`NBFC_INDAS`) | `INTEGRATED_FILING_NBFC_INDAS_1739103_15102026052734_WEB.xml` (`2819cf3f4e16`) | `2026-04-01..2026-09-30` (`half_yearly`, `standalone`, `23` items) | `revenue_from_operations=16127.5200`, `total_income=16315.8000`, `total_expenses=12430.1100`, `finance_costs=12338.1200` |
| `IRFC` (`NBFC_INDAS`) | `INTEGRATED_FILING_NBFC_INDAS_1739103_15102026052734_WEB.xml` (`2819cf3f4e16`) | `2026-07-01..2026-09-30` (`quarterly`, `standalone`, `17` items) | `revenue_from_operations=7866.4100`, `total_income=7924.4600`, `total_expenses=5965.9800`, `finance_costs=5917.0800` |
| `RVNL` (`INDAS`) | `INTEGRATED_FILING_INDAS_1756948_12112026080640_WEB.xml` (`16f81b2e5256`) | `2026-04-01..2026-09-30` (`half_yearly`, `consolidated`, `22` items) | `revenue_from_operations=9022.1900`, `total_income=9298.1700`, `total_expenses=8785.7700`, `finance_costs=191.3300` |
| `RVNL` (`INDAS`) | `INTEGRATED_FILING_INDAS_1756947_12112026080634_WEB.xml` (`15234e7eb1be`) | `2026-07-01..2026-09-30` (`quarterly`, `standalone`, `16` items) | `revenue_from_operations=4663.2700`, `total_income=4818.0100`, `total_expenses=4534.8400`, `finance_costs=91.5600` |
| `TCS` (`INDAS`) | `INTEGRATED_FILING_INDAS_1734607_08102026100810_WEB.xml` (`613039552dfb`) | `2026-04-01..2026-09-30` (`half_yearly`, `consolidated`, `22` items) | `revenue_from_operations=145463.0000`, `total_income=148368.0000`, `total_expenses=111118.0000`, `finance_costs=525.0000` |
| `TCS` (`INDAS`) | `INTEGRATED_FILING_INDAS_1734606_08102026100748_WEB.xml` (`0489821f0a26`) | `2026-07-01..2026-09-30` (`quarterly`, `standalone`, `16` items) | `revenue_from_operations=60441.0000`, `total_income=63490.0000`, `total_expenses=45214.0000`, `finance_costs=206.0000` |
| `HDFCBANK` (`BANKING`) | `INTEGRATED_FILING_BANKING_1740913_17102026054812_WEB.xml` (`41840bebf50e`) | `2026-04-01..2026-09-30` (`half_yearly`, `consolidated`, `20` items) | `revenue_from_operations=185706.9600`, `other_income=76762.0900`, `total_income=262469.0500`, `finance_costs=98293.0600` |
| `HDFCBANK` (`BANKING`) | `INTEGRATED_FILING_BANKING_1740912_17102026054806_WEB.xml` (`8dddcb835403`) | `2026-07-01..2026-09-30` (`quarterly`, `standalone`, `17` items) | `revenue_from_operations=83426.6000`, `other_income=13831.0200`, `total_income=97257.6200`, `finance_costs=48807.4200` |
| `HDFCBANK` (`SEC EDGAR 20-F`) | `CIK0001144967.json` (`6a86c7334d16`; taxonomies: `dei`, `invest`, `us-gaap`, `srt`) | `2024-04-01..2025-03-31` (`annual`, `consolidated`) | `total_income=219012.8100`, `net_interest_income=140448.5600`, `profit_after_tax=67350.8300`, `eps=89.6300 per_share`, `weighted_average_diluted_shares=765.9434 crores`, `total_assets=4818767.1100` (`closing_diluted_shares` absent) |
| `IRFC` (`IR AR PDF`) | `Annual Report 2024-25_0.pdf` (`d07a9016b352`) | `2024-04-01..2025-03-31` (`annual`, `standalone`, `9` items) | `revenue_from_operations=27152.1400`, `total_income=27156.4100`, `total_expenses=20654.4100`, `profit_before_tax=6502.0000`, `profit_after_tax=6502.0000`, `total_assets=488834.6800`, `total_equity=52667.7700`, `total_liabilities=436166.9100`, `operating_cash_flow=8229.5700` (`other_income` absent) |

### T31-R2 Reconciliation Manifest & Database Cleanup (`equityintel.db`)

- `uv run python -m scripts.verify_t31_real_filings` passed all manifest assertions:
  - `[PASS] hdfcbank_sec_edgar_fy25 | sha256=6a86c7334d16... | metrics=9` (`closing_diluted_shares` verified absent)
  - `[PASS] irfc_ar_pdf_fy25 | sha256=d07a9016b352... | metrics=9` (`other_income` verified absent; `profit_after_tax=6502.0000` reconciled)
- Removed the 2 stale `closing_diluted_shares` rows previously mapped from `dei:EntityCommonStockSharesOutstanding` (`Remaining closing_diluted_shares rows: 0`).
- Applied migration `0019_company_filing_source_type` cleanly to both existing `equityintel.db` and fresh test databases.
- Verified `data_sources` rows:
  - `NSE Corporate Financial Results (XBRL)` -> `source_type=EXCHANGE_FILING`, `licensing_status=restricted`
  - `SEC EDGAR XBRL CompanyFacts` -> `source_type=REGULATORY_FILING`, `licensing_status=permitted`
- Verified six-company DB totals:
  - `IREDA`: `2` periods (`annual: 2`), `8` line items (T22 preserved)
  - `INFY`: `2` periods (`annual: 2`), `42` line items (T22 preserved)
  - `IRFC`: `14` periods (`annual: 2, half_yearly: 3, quarterly: 9`), `242` line items
  - `RVNL`: `18` periods (`annual: 2, half_yearly: 4, quarterly: 12`), `288` line items
  - `TCS`: `18` periods (`annual: 2, half_yearly: 4, quarterly: 12`), `288` line items
  - `HDFCBANK`: `20` periods (`annual: 4, half_yearly: 4, quarterly: 12`), `313` line items (2 ordinary-as-diluted rows removed)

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
