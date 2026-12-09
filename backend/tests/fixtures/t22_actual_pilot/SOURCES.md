# T22 Actual Pilot Validation Fixtures

## Tracked Public Source Filings (`SHA256SUMS.txt`)

`7` public filing files are tracked in Git under `backend/tests/fixtures/t22_actual_pilot/` (`6` unique public filings):

1. **SEC EDGAR Form 6-K Filings (`5` filenames representing `4` unique SEC filings; public regulatory filings):**
   - `infy_div_2024_05_31.htm`: `https://www.sec.gov/Archives/edgar/data/1067491/000106749124000014/exv99w03.htm` (filing date `2024-04-18`) — FY24 Final/Special Dividend evidence (`2024-05-31`).
   - `infy_div_2024_10_29.htm`: `https://www.sec.gov/Archives/edgar/data/1067491/000106749124000032/exv99w03.htm` (filing date `2024-10-17`) — FY25 Interim Dividend evidence (`2024-10-29`).
   - `infy_indas_fy25_exv99w03.htm` and byte-identical alias `infy_div_2025_05_30.htm`: `https://www.sec.gov/Archives/edgar/data/1067491/000106749125000008/exv99w03.htm` (filing date `2025-04-17`) — **one unique SEC filing with two uses**: (a) FY25 and comparative FY24 consolidated Ind AS statements, and (b) FY25 Final Dividend verification (`2025-05-30`).
   - `infy_div_2025_10_27.htm`: `https://www.sec.gov/Archives/edgar/data/1067491/000106749125000034/exv99w03.htm` (filing date `2025-10-16`) — FY26 Interim Dividend evidence (`2025-10-27`).
2. **Government of India Press Information Bureau (PIB) Releases (`2` unique releases; public official releases):**
   - `ireda_pib_fy24.html`: `https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID=2018321&reg=48&lang=2` (`2024-04-20T15:24:00Z`).
   - `ireda_pib_fy25.html`: `https://www.pib.gov.in/PressReleasePage.aspx?PRID=2121943&reg=3&lang=2` (`2025-04-15T19:53:00Z`).

## On-Demand TejHQ Secondary Dataset (`TEJHQ_SHA256SUMS.txt`)

- **Upstream Dataset:** `tejhq/indian-markets` (`https://huggingface.co/datasets/tejhq/indian-markets`), queried via `https://datasets-server.huggingface.co/filter`.
- **Upstream Pipeline & License:** `https://github.com/tejhq/tej-bazaar` (`LICENSE`: MIT). As stated in `https://github.com/tejhq/tej-bazaar#license`, **the MIT license covers the upstream pipeline code only, not the exchange-derived data** (`exchange-public-data`; TejHQ holds no exchange license and cannot grant redistribution rights on NSE/BSE's behalf).
- **Redistribution Policy:** Because redistribution rights for TejHQ market/actions data are not established, TejHQ JSON files are **not** committed to Git.
- **Required Preparation Command (Clean Clone):**
  ```bash
  cd backend && uv run python -m scripts.prepare_t22_fixtures
  ```
- **Integrity Verification (`TEJHQ_SHA256SUMS.txt`):** `TEJHQ_SHA256SUMS.txt` pins the SHA-256 digests of the `17` fetched raw HTTP response byte payloads (`8` IREDA `nse` pages, `8` INFY `nse` pages, `1` INFY `actions` page) stored in gitignored `backend/tests/fixtures/t22_actual_pilot/tejhq/`.
