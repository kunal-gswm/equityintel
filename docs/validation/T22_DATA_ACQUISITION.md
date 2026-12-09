# T22 — Data Acquisition Unblock and Pilot Preparation

**Base Commit:** `6b6df1db45ba2a7cd3150f84bb609bb36dad900b`  
**Status:** Pilot data acquired and ingested idempotently with raw source artifacts and provenance chains.

---

## 1. Repository Evaluation

| Repository | Maintenance (GitHub) | Open Issues | Code / Data License | Endpoint / Environment Result | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `jugaad-py/jugaad-data` | Pushed `2026-11-21` | 28 | No SPDX license (`None`, informal "YOLO"); NSE ToS caveats | Scrapes `nseindia.com` / `nsearchives.nseindia.com`; direct `nsearchives.nseindia.com` request timed out (`ReadTimeout`) | **Rejected** |
| `tejhq/tej-bazaar` (`tejhq/indian-markets`) | Pushed `2026-12-03` | 3 | **MIT** code; `exchange-public-data` derived from official NSE (`2010-01-04`+) & BSE (`2024-07-08`+) Bhavcopies | `datasets-server.huggingface.co/filter` returned `200 OK` without auth/scraping; handles legacy + UDiFF formats | **Selected** (NSE EOD OHLCV) |
| `RuchiTanmay/bseindia` | Pushed `2026-04-23` | 1 | **Apache-2.0** | `api.bseindia.com` returned `HTTP 403` to direct `httpx` requests | **Rejected** |
| `dhananjaym182/india-xbrl-filings` | Pushed `2026-10-01` | 0 | **MIT** (experimental, personal/educational caveats) | No normalized XBRL parser | **Rejected** |

---

## 2. Pilot Company Identities

| Field | Pilot 1 (Lender / NBFC) | Pilot 2 (Non-Financial Operating Company) |
| :--- | :--- | :--- |
| **Legal Name** | Indian Renewable Energy Development Agency Limited | Infosys Limited |
| **Common Name** | IREDA | Infosys |
| **CIN** | `L65100DL1987GOI027265` | `L85110KA1981PLC013115` |
| **ISIN** | `INE202E01016` | `INE009A01021` |
| **Primary Listing** | `NSE:IREDA` (Series `EQ`, `ACTIVE`) | `NSE:INFY` (Series `EQ`, `ACTIVE`) |
| **BSE Scrip Code (ref)** | `544026` | `500209` |
| **Sector / Industry** | `Financial Services` / `NBFC` | `Information Technology` / `IT Services` |
| **T14 Sector Template** | `lender_nbfc` | `non_financial_operating_company` |

---

## 3. Financial Statement Source Documents & Mapping

### A. Infosys Limited (`consolidated`, INR Crores)
- **Source Document:** US SEC EDGAR Form 6-K (`0001067491-25-000008`, filed `2025-04-17`) Exhibit 99.3 (`https://www.sec.gov/Archives/edgar/data/1067491/000106749125000008/exv99w03.htm`), `164,066` bytes stored verbatim in `RawPayload` (`text/html`).
- **Structural Extraction:** Tables are matched by required statement headings, row labels, and fiscal-year column headers (`2025`, `2024`), failing explicitly on structural changes.
- **Reported vs. Derived Values (`FY 2024-25` / `FY 2023-24`):**
  - **Reported (`20` lines/period):** `revenue_from_operations` (`162,990` / `153,670`), `other_income` (`3,600` / `4,711`), `total_income` (`166,590` / `158,381`), `total_expenses` (`128,982` / `122,393`), `finance_cost` (`416` / `470`), `profit_before_tax` (`37,608` / `35,988`), `profit_after_tax` (`26,750` / `26,248`), `basic_eps` (`64.50` / `63.39`), `diluted_eps` (`64.34` / `63.29`), `current_assets` (`97,099` / `89,432`), `cash_and_equivalents` (`24,455` / `14,786`), `total_assets` (`148,903` / `137,814`), `total_equity` (`96,203` / `88,461`), `current_liabilities` (`42,850` / `38,794`), `total_equity_and_liabilities` (`148,903` / `137,814`), `operating_cash_flow` (`35,694` / `25,210`), `investing_cash_flow` (`-1,946` / `-5,009`), `financing_cash_flow` (`-24,161` / `-17,504`), `net_change_in_cash` (`9,587` / `2,697`), `capital_expenditure` (`2,237` / `2,201`).
  - **Derived (`1` line/period):** `ebit` (`34,424` / `31,747`), computed as `(total_income - other_income) - (total_expenses - finance_cost)` and explicitly tagged in `notes` and `original_label`. Reconciles to Infosys's reported FY25 operating margin (`34,424 / 162,990 = 21.12%`).
  - **Unavailable / Intentionally Omitted:**
    - `total_debt`: The condensed Ind AS balance sheet reports non-current (`5,772` / `6,400`) and current (`2,455` / `1,959`) lease liabilities with no separate borrowings line item; lease liabilities alone are not mapped to `total_debt`.
    - `closing_diluted_shares`: Not explicitly printed in `exv99w03.htm` and not inferred.
- **T10 Quality Results:** `9/9` rules `passed` for both `FY 2023-24` and `FY 2024-25`.

### B. IREDA (`standalone`, INR Crores)
- **Source Documents:**
  - **FY 2024-25:** Government of India PIB Delhi release (`PRID=2121943`, `2025-04-15T19:53:00Z`, `https://www.pib.gov.in/PressReleasePage.aspx?PRID=2121943&reg=3&lang=2`), `104,904` bytes stored verbatim in `RawPayload` (`text/html`). Official audited PDF (`https://www.ireda.in/IredaWebPortal/documents/investors/financial-results/audited/2024-25-q4-31-03-2025.pdf`, `9,640,829` bytes) was downloaded locally and verified to be a scanned image PDF (`28` embedded JPEGs) without extractable text.
  - **FY 2023-24:** Government of India PIB Delhi release (`PRID=2018321`, `2024-04-20T15:24:00Z`, `https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID=2018321&reg=48&lang=2`), `127,683` bytes stored verbatim in `RawPayload` (`text/html`).
- **Directly Reported & Parsed Values:**
  - `FY 2024-25` (`4` lines): `revenue_from_operations = 6742`, `profit_before_tax = 2104`, `profit_after_tax = 1699`, `total_equity = 10266` (`Net Worth`).
  - `FY 2023-24` (`4` lines): `profit_before_tax = 1685.24`, `profit_after_tax = 1252.23`, `total_equity = 8559.43` (`Net worth`), `net_npa = 0.99%`.
- **Unavailable Fields (Scanned PDF Limitation):** `total_assets`, `total_debt`, `finance_cost`, `cash_and_equivalents`, `gross_npa`, `capital_adequacy_ratio`, `basic_eps`, `closing_diluted_shares`, and FY24 `revenue_from_operations` are present only in scanned/image PDFs or secondary summaries and are intentionally left unavailable rather than manually transcribed.
- **T10 Quality Results:** `5` rules `passed`, `4` rules `insufficient_data` for both `FY 2023-24` and `FY 2024-25`.

---

## 4. Dividend Event-Level Evidence (`NSE:INFY`)

| Ex-Date | Record Date (Parsed) | Type | Stored Amount (INR) | Status | Official Company Filing Evidence (SEC 6-K `exv99w03.htm`) | Secondary Exchange-Derived Corroboration (`tejhq/indian-markets` `actions`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `2024-05-31` | `2024-05-31` | Final | `20.00` | `verified` | `0001067491-24-000014/exv99w03.htm` (filed `2024-04-18`) | `NSE` `ex_date=2024-05-31`, `record_date=2024-05-31`, `cash_amount=28.0` (aggregate), `raw_subject`: `Annual General Meeting/Special Dividend - Rs 8 Per Share /Dividend - Rs 20 Per Share` |
| `2024-10-29` | `2024-10-29` | Interim | `21.00` | `verified` | `0001067491-24-000032/exv99w03.htm` (filed `2024-10-17`) | `NSE` `ex_date=2024-10-29`, `record_date=2024-10-29`, `cash_amount=21.0`, `raw_subject`: `Interim Dividend - Rs 21 Per Share` |
| `2025-05-30` | `2025-05-30` | Final | `22.00` | `verified` | `0001067491-25-000008/exv99w03.htm` (filed `2025-04-17`) | `NSE` `ex_date=2025-05-30`, `record_date=2025-05-30`, `cash_amount=22.0`, `raw_subject`: `Dividend - Rs 22 Per Share` |
| `2025-10-27` | `2025-10-27` | Interim | `23.00` | `verified` | `0001067491-25-000034/exv99w03.htm` (filed `2025-10-16`) | `NSE` `ex_date=2025-10-27`, `record_date=2025-10-27`, `cash_amount=23.0`, `raw_subject`: `Interim Dividend - Rs 23 Per Share` |

- **Source Classification:** SEC EDGAR Form 6-K `exv99w03.htm` filings are **official company filing evidence** furnished to stock exchanges. `tejhq/indian-markets` (`config="actions"`) is a **third-party secondary aggregation** derived from NSE corporate-action circulars (NOT a direct official NSE/BSE API response).
- **Dual-Source Component Verification:** A dividend is marked `verified` only when (1) the company's `exv99w03.htm` confirms the amount and explicitly states `record_date`, and (2) the secondary `actions` feed confirms `exchange="NSE"`, `type="dividend"`, matching `ex_date`, matching `record_date`, and component-consistent amounts (`cash_amount == component` for single-component rows, or `cash_amount == sum(components)` with an unambiguous non-special component match for `2024-05-31`: `8 + 20 = 28.0`).
- **Duplicate Same-Ex-Date Feed Evidence:** All matching `actions` feed rows for an `ex_date` are preserved without overwriting. Exact duplicate rows (identical `ex_date`, `record_date`, `type`, `cash_amount`, `raw_subject`, and parsed components) deduplicate cleanly, whereas any conflicting rows for the same `ex_date` leave the event `unverified`.
- **Actions-Feed Provenance:** Every paginated HTTP response from `datasets-server.huggingface.co/filter` (`config="actions"`, `where="\"symbol\"='INFY'"`) is preserved verbatim as a `RawPayload` + `SourceRetrieval` + `NormalizedRecord` (`record_domain="corporate_action_exchange_feed_page"`), idempotently even if `CorporateAction` rows already exist.
- *Limitations:*
  - Direct live `nseindia.com` requests timed out and `api.bseindia.com` returned `HTTP 403` in this environment; direct official exchange corporate-action responses could not be retrieved.
  - `corporate_actions` enforces unique `(security_id, ex_date, action_type)`. Infosys's FY24 Special Dividend (`₹8.00` on `2024-05-31`) cannot be stored as a separate `DIVIDEND` row on `2024-05-31` and is documented in `notes` without silently combining amounts.

---

## 5. Market Data Dataset Provenance & Validation

- **Dataset & Paginated API Requests:** `datasets-server.huggingface.co/filter` over `tejhq/indian-markets` (`config="nse"`, `split="train"`, `where="\"symbol\"='<SYM>' AND \"year\">=2024"`, `length=100`).
- **Exact Page-Level Response Preservation:** Each of the `16` pagination HTTP responses (`8` pages for `IREDA`, `8` pages for `INFY`, offsets `0..700`) is stored verbatim as its own `RawPayload` (`application/json`) linked to a `SourceRetrieval` (`source_url`, `retrieved_at`, `http_status = 200`) and a `NormalizedRecord` (`record_domain = "market_data_api_page"`) capturing `dataset`, `config`, `split`, `where`, `offset`, `length`, `returned_rows`, `num_rows_total = 729`, and `sha256`.
- **Raw Responses vs. Normalized Rows:** Raw HTTP response bodies (`tejhq_nse_*_page_*.json`) are preserved separately from the combined normalized row array (`tejhq_nse_*.json`) and the NSE CSV passed to `md_service.ingest_daily_ohlcv()`. Incomplete or checksum-mismatched pagination raises `ValueError` and aborts before ingestion.
- **Coverage:** `729` unadjusted NSE `EQ` trading sessions (`2024-01-01` to `2026-12-08`) each for `IREDA` and `INFY`.
- **Provenance Limitation:** TejHQ is an MIT-licensed secondary aggregation derived from official NSE Bhavcopies.

---

## 6. Provenance, Idempotency & Safe Rebuild Strategy

- **Actual Acquisition Verification (`equityintel.db`):** Cleanly rebuilt via `alembic upgrade head` and two consecutive runs of `python -m scripts.acquire_pilot_data`:
  - Run 1: `729` market bars + `2` financial periods each for `IREDA` and `INFY`, `4` `verified` `INFY` dividends, `16` `market_data_api_page` records, `1` `corporate_action_exchange_feed` record.
  - Run 2: `0` new bars (`729` skipped each), `0` new dividends, `0` new financial periods.
- **Synthetic Automated Test Coverage:** `backend/tests/test_pilot_acquisition.py` uses clearly labelled synthetic HTML/JSON fixtures (not live filings) to regression-test parser failures, pagination sequence/total/checksum enforcement, dividend verification failures, provenance chains, and idempotency.
- **Safe Correction Strategy:** Historical records are never mutated in-place; when correcting pilot acquisition provenance in local development, remove the local SQLite file, run `alembic upgrade head`, and re-run `python -m scripts.acquire_pilot_data`.
