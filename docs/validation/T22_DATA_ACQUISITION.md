# T22 — Data Acquisition Unblock and Pilot Preparation

**Base Commit:** `3bf6d0009c4436556f1cbe44fb4b362c4d03f44f`  
**Status:** Pilot data acquired and ingested idempotently; ready for full T22 independent reconciliation.

---

## 1. Repository Evaluation

| Repository | Maintenance (GitHub) | Open Issues | Code / Data License | Endpoint / Environment Result | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `jugaad-py/jugaad-data` | Pushed `2026-11-21` | 28 | No SPDX license (`None`, informal "YOLO"); NSE ToS caveats | Scrapes `nseindia.com` / `nsearchives.nseindia.com`; direct `nsearchives.nseindia.com` request timed out (`ReadTimeout`) in this environment | **Rejected** |
| `tejhq/tej-bazaar` (`tejhq/indian-markets`) | Pushed `2026-12-03` | 3 | **MIT** code; `exchange-public-data` derived from official NSE (since `2010-01-04`) & BSE (since `2024-07-08`) Bhavcopies | `datasets-server.huggingface.co/filter` over `tejhq/indian-markets` returned `200 OK` without auth/scraping; handles legacy + UDiFF formats | **Selected** (NSE EOD OHLCV) |
| `RuchiTanmay/bseindia` | Pushed `2026-04-23` | 1 | **Apache-2.0** | `api.bseindia.com` returned `HTTP 403` to direct `httpx` requests | **Rejected** |
| `dhananjaym182/india-xbrl-filings` | Pushed `2026-10-01` | 0 | **MIT** (README carries personal/educational caveats; experimental) | No normalized XBRL parser suitable for automated production ingestion | **Rejected** |

**Official Financial Filing Sources Used:**
- **Infosys Limited (`INFY`):** US SEC EDGAR Form 6-K (`0001067491-25-000008`, filed `2025-04-17`) Exhibit 99.3 (`https://www.sec.gov/Archives/edgar/data/1067491/000106749125000008/exv99w03.htm`), which is Infosys's official Ind AS INR stock-exchange release submitted to NSE/BSE (`200 OK`, public government archive).
- **IREDA (`IREDA`):** Official audited FY2024–25 and FY2023–24 standalone figures published via IREDA's official exchange/statutory releases (`https://ireda.in/financial-results`, Board approval `2025-04-15`) and PIB Government of India release (`pib.gov.in`).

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

## 3. Acquired Data Coverage (Actual DB Counts)

### A. Market Data (`market_observations`, `adjustment_policy = unadjusted`)
- **IREDA (`NSE:IREDA`):** `729` daily OHLCV bars (`2024-01-01` to `2026-12-08`), source `TejHQ Indian Markets (NSE Bhavcopy Parquet)`.
- **Infosys (`NSE:INFY`):** `729` daily OHLCV bars (`2024-01-01` to `2026-12-08`), source `TejHQ Indian Markets (NSE Bhavcopy Parquet)`.
- Weekends and exchange holidays are not fabricated or treated as zero-price rows.

### B. Corporate Actions (`corporate_actions`)
- **Infosys (`NSE:INFY`):** `4` verified `DIVIDEND` records (`2024-05-31`: ₹20.00 final, `2024-10-29`: ₹21.00 interim, `2025-05-30`: ₹22.00 final, `2025-10-27`: ₹23.00 interim).
  - *Limitation:* `corporate_actions` enforces uniqueness on `(security_id, ex_date, action_type)`. Infosys's FY24 Special Dividend (`₹8.00`) shared `ex_date = 2024-05-31` with the FY24 Final Dividend (`₹20.00`) and could not be stored as a second `DIVIDEND` row on the same date; this is recorded in `notes` without altering schema or silently summing/discarding provenance.
- **IREDA (`NSE:IREDA`):** `0` corporate actions (none declared in 2024–2025).

### C. Financial Statements & T10 Quality Validation
- **Infosys (`consolidated`, INR Crores):**
  - `FY 2023-24` (`2023-04-01` to `2024-03-31`, `published_at = 2024-04-18T12:00:00Z`): `22` line items; **9/9 T10 rules `passed`**.
  - `FY 2024-25` (`2024-04-01` to `2025-03-31`, `published_at = 2025-04-17T12:00:00Z`): `22` line items; **9/9 T10 rules `passed`**.
  - *Missing/unusable fields:* `closing_diluted_shares` is not explicitly printed in `exv99w03.htm` (only paid-up share capital and Basic/Diluted EPS are reported) and was intentionally not inferred.
- **IREDA (`standalone`, INR Crores):**
  - `FY 2023-24` (`2023-04-01` to `2024-03-31`, `published_at = 2024-04-19T12:00:00Z`): `11` line items; **5 T10 rules `passed`**, **4 `insufficient_data`**.
  - `FY 2024-25` (`2024-04-01` to `2025-03-31`, `published_at = 2025-04-15T12:00:00Z`): `13` line items; **5 T10 rules `passed`**, **4 `insufficient_data`**.
  - *Missing/unusable fields:* `ireda.in/financial-results` returned `404` to direct `httpx`, so `other_income`, `total_expenses`, `total_equity_and_liabilities`, and `operating_cash_flow` remain omitted rather than fabricated, causing T10 arithmetic identity checks to report `insufficient_data`.

---

## 4. Provenance, Checksums, and Idempotency Verification

- **Raw storage:** Raw downloaded artifacts are stored locally in `backend/data/pilot_raw/` (gitignored via `.gitignore`).
- **Provenance integrity:** `20` `raw_payloads` rows and `20` `normalized_records` rows persisted; `0` SHA-256 `payload_checksum` mismatches; `0` broken links across `normalized_records` -> `source_retrievals` -> `data_sources` / `raw_payloads`.
- **Idempotency:** Re-running `python -m scripts.acquire_pilot_data` resulted in `0` new market bars (`729` skipped each), `0` new corporate actions, and `0` new financial periods.
