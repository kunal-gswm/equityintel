# T22 — End-to-End Pilot Research Validation Report

**Baseline Commit:** `edfd5e6d8077c4c5ac0a32d253a6f81b3ee1d1b7`  
**Fixture Storage Location:** `backend/tests/fixtures/t22_actual_pilot/` (`30` tracked verbatim pilot artifacts + `SHA256SUMS.txt` + `SOURCES.md`)  
**Evidence Basis:** Actual acquired pilot artifacts tracked under `backend/tests/fixtures/t22_actual_pilot/` and ingested via `run_pilot_ingestion()` into an isolated SQLite test database (`tests/test_t22_pilot_validation.py`), with no synthetic fallback.  
**Evaluation As-Of Date:** `2026-12-08` (historical cutoff test at `2025-04-16`)

---

## 1. Fixture Portability, Licensing & Evidence Separation

- **Redistribution & Licensing Decision:** Redistribution is **permitted** for all `30` required pilot artifacts:
  - **SEC EDGAR Form 6-K filings** (`5` `.htm` files): public U.S. regulatory filings (`sec.gov/Archives/edgar/data/1067491/...`).
  - **Government of India PIB releases** (`2` `.html` files): official public press releases (`pib.gov.in`, `PRID=2018321`, `PRID=2121943`).
  - **`tejhq/indian-markets` (`tejhq/tej-bazaar`)** (`23` `.json` files: `8` IREDA market pages + manifest + combined, `8` INFY market pages + manifest + combined, `1` INFY actions page + manifest + combined): **MIT License**, secondary aggregation derived from official NSE Bhavcopies and corporate-action circulars.
  - The `9.6 MB` scanned `ireda_audited_fy25.pdf` is excluded because `run_pilot_ingestion()` does not ingest it.
- **Fixture Preparation:** No external download step is required on a clean clone; all `30` verbatim artifacts, `SHA256SUMS.txt`, `SOURCES.md`, and `.gitattributes` (`*.htm -text`, `*.html -text`, `*.json -text` to prevent Git CRLF rewriting) are tracked directly in Git under `backend/tests/fixtures/t22_actual_pilot/`. `backend/data/` and `*.db` remain excluded by `.gitignore`.
- **Clean-Clone Verification:** Verified from a fresh `git clone --branch main --single-branch` in an isolated directory with zero untracked `backend/data/` or `*.db` files:
  - `uv sync --extra dev`: installed dependencies cleanly.
  - `uv run ruff check .`: `All checks passed!`
  - `uv run pytest tests/test_t22_pilot_validation.py -v`: `4 passed, 1 warning in 26.70s` (including all `30` `SHA256SUMS.txt` byte-for-byte checks).
  - `uv run pytest -q`: `127 passed, 13 warnings in 101.01s`.
- **Actual-Data Acceptance Evidence (`tests/test_t22_pilot_validation.py`):** All 4 tests verify `SHA256SUMS.txt` on disk before ingestion and trace each `FinancialPeriod`, `CorporateAction`, `corporate_action_exchange_feed_page`, and all `16` `market_data_api_page` `NormalizedRecord`s to their exact `SourceRetrieval` and `RawPayload.payload_checksum`. The fixture fails explicitly (`pytest.fail`) if any tracked artifact or checksum is missing.
- **Synthetic Unit-Test Evidence (`tests/test_pilot_acquisition.py`):** `_create_raw_fixtures` is retained strictly for parser/unit/edge-case tests (malformed pagination, conflicting duplicate dividend rows, missing record dates) and is completely separate from T22 end-to-end acceptance.
- **Automated Assertions vs. Manual Checks:** Every `PASS` in Section 2 is backed by executable `assert` statements in `tests/test_t22_pilot_validation.py`. Exploratory inspection queries against `backend/equityintel.db` were used only as cross-checks.

---

## 2. Acceptance Criteria Summary

| Criterion | Status | Evidence & Automated Enforcement |
| :--- | :--- | :--- |
| Actual pilot records & provenance checksums | **PASS** | `test_t22_actual_pilot_fixture_and_provenance` asserts `INE202E01016` / `IREDA` (`729` bars, `2024-01-01`..`2026-12-08`), `INE009A01021` / `INFY` (`729` bars, `2024-01-01`..`2026-12-08`), FY24/FY25 periods & publication timestamps, `4` verified INFY dividends, and SHA-256 matches against `RawPayload.payload_checksum`. |
| Data quality (T10) & missing-data preservation | **PASS** | IREDA FY24/FY25 preserve `5 passed` and `4 insufficient_data` rules per period; Infosys FY24/FY25 pass all `9` rules. Missing inputs remain missing (`None`), never zero-filled. |
| Sector suitability & gating (T14/T15) | **PASS** | `test_t22_sector_suitability_valuations_risks_and_frameworks` asserts `lender_nbfc` (`1.0.0`) for IREDA, `non_financial_operating_company` (`1.0.0`) for Infosys, inapplicable vs. missing-input separation, `fcff_dcf` `unsuitable` for IREDA, and all T15/T16/T17 statuses. |
| Valuation numerical completion (T15) | **BLOCKED** | Gating is `PASS`, but intrinsic numerical valuation outputs are `BLOCKED` (`insufficient_data`) by missing upstream filing inputs (`closing_diluted_shares`, `weighted_average_diluted_shares`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`, `total_debt`). |
| Independent `Decimal` calculation reconciliation | **PASS** | `test_t22_independent_decimal_reconciliation` independently computes from persisted `FinancialLineItem`s and `729`-bar `MarketObservation`s and asserts exact equality for all documented ratios, YoY growth rates, and `SMA-20`, `SMA-50`, `ROC-12`, and `OBV` for both companies. |
| Temporal integrity (`2025-04-16` cutoff) | **PASS** | `test_t22_temporal_integrity_reports_pdf_and_reproducibility` asserts IREDA FY25 (`published_at=2025-04-15 19:53`) is eligible, Infosys FY25 (`published_at=2025-04-17 12:00`) is excluded in favor of FY24 (`2024-04-18 12:00`), `latest_market_observation_date <= 2025-04-16`, and `2026-12-08` derived runs are excluded. |
| Research reports & PDF/API parity (T18/T19) | **PASS** | `test_t22_temporal_integrity_reports_pdf_and_reproducibility` asserts all `8` ordered sections, claim classifications + `source_ref` provenance, JSON API parity, and extracted PDF text containing actual values (`1699`, `6742`, `crores` for IREDA; `162990`, `26750`, `95818`, `crores` for Infosys), `2025-03-31`, and `[REPORTED FACT]` / `[CALCULATED RESULT]` for **both** companies. |
| Reproducibility & immutability (T21) | **PASS** | `test_t22_temporal_integrity_reports_pdf_and_reproducibility` recomputes `compute_report_content_checksum` and `compute_reproducibility_hash`, asserts `exact_match` on rerun, `assumptions_or_config_changed` on scenario runs, and immutability of baseline checksum/hash/sections for **both** companies. |

---

## 3. Actual Source Artifacts & SHA-256 Checksums

| Artifact (`backend/tests/fixtures/t22_actual_pilot/`) | Role | Verified `RawPayload.payload_checksum` (SHA-256) |
| :--- | :--- | :--- |
| `ireda_pib_fy24.html` | IREDA FY24 PIB Press Release (`text/html`, UTF-8 normalized) | `4df78c97ff5f7548e6b1658ba9a292d8288f7827f6a8f5d204673e05705c9d5e` |
| `ireda_pib_fy25.html` | IREDA FY25 PIB Press Release (`text/html`, UTF-8 normalized) | `9ab6eae07462e2d2a2445b760d4193b6fb44a9e99e68f9747e46d83d67004ce8` |
| `infy_indas_fy25_exv99w03.htm` | Infosys FY25 SEC Form 6-K `exv99w03.htm` | `d8b510f60e254b861cda1dadeda882e98a3fb850fe4194bc3bcc319abf056082` |
| `infy_div_2024_05_31.htm` | Infosys FY24 Final/Special Dividend SEC 6-K | `5d468a96025957e3b79743a8c267554b40f8eb2c47a121864532fa7ab42e5513` |
| `infy_div_2024_10_29.htm` | Infosys FY25 Interim Dividend SEC 6-K | `b7f3ebe9b6f9e8816dde8fcba1897caf7dcd0ff0d066e5d28f6f14ef4c38b2e9` |
| `infy_div_2025_05_30.htm` | Infosys FY25 Final Dividend SEC 6-K | `d8b510f60e254b861cda1dadeda882e98a3fb850fe4194bc3bcc319abf056082` |
| `infy_div_2025_10_27.htm` | Infosys FY26 Interim Dividend SEC 6-K | `301a942f5c5912c2791fdddafacde0de657a0c356bb065682611ecd20437d712` |
| `tejhq_actions_INFY_page_0.json` | TejHQ `actions` secondary feed (`INFY`) | `72cfc17e79baafda9cafdab759fabcb98e4a8b5ccbd7194d348afbb324412f74` |
| `tejhq_nse_IREDA_page_0..700.json` | TejHQ `nse` EOD pages (`8` pages, `729` rows) | Page 0: `a5a0fc37b49ff54f2cd45c8bf37d94fa667b4867f79df236b75941a969bf6d8b` (all 8 pages verified) |
| `tejhq_nse_INFY_page_0..700.json` | TejHQ `nse` EOD pages (`8` pages, `729` rows) | Page 0: `5b8bd0a2fbafcf83e6a24172da6cf32d6ba28566c103e15bda38f74df6b81536` (all 8 pages verified) |

---

## 4. Independent Calculation Reconciliation (`Decimal`)

All values below are asserted programmatically in `test_t22_independent_decimal_reconciliation` by extracting persisted `FinancialLineItem` and `MarketObservation` rows and computing expected values independently with `Decimal` arithmetic (`ROUND_HALF_UP`).

### 4.1 Fundamental Ratios (T11, rounded to `1e-6`)

| Company | Period | Ratio ID | Formula & Inputs | App Output | Independent `Decimal` | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| IREDA | FY24 | `roe` | `1252.23 / 8559.43` (single-period fallback) | `0.146298` | `0.146298` | `0.000000` |
| IREDA | FY25 | `roe` | `1699 / ((8559.43 + 10266) / 2)` | `0.180501` | `0.180501` | `0.000000` |
| IREDA | FY25 | `net_profit_margin` | `1699 / 6742` | `0.252002` | `0.252002` | `0.000000` |
| Infosys | FY25 | `net_profit_margin` | `26750 / 162990` | `0.164120` | `0.164120` | `0.000000` |
| Infosys | FY25 | `operating_profit_margin` | `34424 / 162990` | `0.211203` | `0.211203` | `0.000000` |
| Infosys | FY25 | `roe` | `26750 / ((88116 + 95818) / 2)` | `0.290865` | `0.290865` | `0.000000` |
| Infosys | FY25 | `roa` | `26750 / ((137814 + 148903) / 2)` | `0.186595` | `0.186595` | `0.000000` |
| Infosys | FY25 | `roce` | `34424 / (((137814 - 38794) + (148903 - 42850)) / 2)` | `0.335724` | `0.335724` | `0.000000` |
| Infosys | FY25 | `current_ratio` | `97099 / 42850` | `2.266021` | `2.266021` | `0.000000` |
| Infosys | FY25 | `cash_ratio` | `24455 / 42850` | `0.570712` | `0.570712` | `0.000000` |
| Infosys | FY25 | `asset_turnover` | `162990 / ((137814 + 148903) / 2)` | `1.136940` | `1.136940` | `0.000000` |

### 4.2 Growth Analytics (T12, `annual_yoy`, rounded to `1e-4`)

| Company | Metric ID | Formula (`(curr - prev) / prev * 100`) | App Output (%) | Independent `Decimal` (%) | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- |
| IREDA | `net_profit_growth` | `(1699 - 1252.23) / 1252.23 * 100` | `35.6780` | `35.6780` | `0.0000` |
| IREDA | `total_equity_growth` | `(10266 - 8559.43) / 8559.43 * 100` | `19.9379` | `19.9379` | `0.0000` |
| Infosys | `revenue_growth` | `(162990 - 153670) / 153670 * 100` | `6.0649` | `6.0649` | `0.0000` |
| Infosys | `operating_profit_growth` | `(34424 - 31747) / 31747 * 100` | `8.4323` | `8.4323` | `0.0000` |
| Infosys | `net_profit_growth` | `(26750 - 26248) / 26248 * 100` | `1.9125` | `1.9125` | `0.0000` |
| Infosys | `total_assets_growth` | `(148903 - 137814) / 137814 * 100` | `8.0464` | `8.0464` | `0.0000` |
| Infosys | `total_equity_growth` | `(95818 - 88116) / 88116 * 100` | `8.7408` | `8.7408` | `0.0000` |
| Infosys | `operating_cash_flow_growth` | `(35694 - 25210) / 25210 * 100` | `41.5867` | `41.5867` | `0.0000` |
| Infosys | `free_cash_flow_growth` | `(33457 - 23009) / 23009 * 100` | `45.4083` | `45.4083` | `0.0000` |

### 4.3 Technical Indicators (T13, `2026-12-08`, `unadjusted`, `729` bars, rounded to `1e-6`)

| Security | Indicator | Convention / Formula | App Output | Independent `Decimal` | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `IREDA` | `sma:period=20` | Mean of last 20 closes | `123.550500` | `123.550500` | `0.000000` |
| `IREDA` | `sma:period=50` | Mean of last 50 closes | `113.282800` | `113.282800` | `0.000000` |
| `IREDA` | `roc:period=12` | `(C_t - C_{t-12}) / C_{t-12} * 100` | `-5.654854` | `-5.654854` | `0.000000` |
| `IREDA` | `obv:default` | Cumulative signed volume (`OBV_0 = V_0 = 49275011`) | `2677130840.000000` | `2677130840.000000` | `0.000000` |
| `INFY` | `sma:period=20` | Mean of last 20 closes | `1151.715000` | `1151.715000` | `0.000000` |
| `INFY` | `sma:period=50` | Mean of last 50 closes | `1118.349000` | `1118.349000` | `0.000000` |
| `INFY` | `roc:period=12` | `(C_t - C_{t-12}) / C_{t-12} * 100` | `12.546937` | `12.546937` | `0.000000` |
| `INFY` | `obv:default` | Cumulative signed volume (`OBV_0 = V_0 = 2808451`) | `-36211348.000000` | `-36211348.000000` | `0.000000` |

---

## 5. Known Unresolved Limitations

1. **No Official NSE/BSE Exchange Holiday Calendar:** Market-price freshness uses the observed-session proxy (`holiday_calendar_applied: false`).
2. **Intrinsic Valuations Blocked (`BLOCKED`):** Missing upstream filing inputs (`closing_diluted_shares`, `weighted_average_diluted_shares`, `total_debt` for Infosys; `gross_npa`, `net_npa`, `capital_adequacy_ratio` for IREDA) prevent numerical valuation outputs without fabricating inputs.
3. **Same-Ex-Date Dividend Uniqueness:** `corporate_actions` enforces unique `(security_id, ex_date, action_type)`, so Infosys's FY24 Special Dividend (`₹8.00` on `2024-05-31`) is recorded in `notes` rather than as a separate row.
4. **Secondary Market & Actions Aggregation Source:** `tejhq/indian-markets` is a third-party secondary aggregation derived from NSE Bhavcopies and corporate-action circulars, not a direct official NSE/BSE API response.
