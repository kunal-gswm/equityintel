# ADR-0004: Historical Market Data Ingestion

Status: Accepted  
Date: 2026-12-08  
Task: T07 — Historical market data ingestion

## Context

EQUITYINTEL needs daily historical OHLCV ingestion for NSE/BSE securities with strict provenance, unit clarity, OHLC validation, duplicate detection, and no fabrication of missing sessions.

## Provider Selection and Licensing Assessment

| Candidate | Coverage | Licensing / Terms | Decision |
| :--- | :--- | :--- | :--- |
| **NSE Official EOD Bhavcopy / Historical CSV** | NSE equities (`EQ`, `BE`, etc.) | Publicly accessible for individual viewing/research; automated bulk retrieval, redistribution, and commercial use are restricted under NSE terms (`licensing_status = 'restricted'`; use `'unknown'` for automated live scraping until written clearance). | **Selected** |
| Yahoo Finance (`yfinance`) | NSE/BSE (unofficial) | Undocumented endpoints; Yahoo ToS prohibits automated scraping and commercial use; no exchange redistribution rights. | Rejected |
| Broker APIs (Upstox / DhanHQ) | NSE/BSE | Requires individual demat/broker account credentials; redistribution prohibited. | Deferred |
| Twelve Data | Global + NSE/BSE | Free tier delays or restricts Indian exchange data; commercial use prohibited on free tier. | Deferred |

### Licensing & Reference URLs
- Official NSE Terms of Use: `https://www.nseindia.com/terms-of-use`
- Official NSE Data & Analytics products: `https://www.nseindia.com/products-services/nse-data-and-analytics`
- **Permission distinction**: Public access to view or manually download end-of-day Bhavcopy files for personal/non-commercial research does not grant blanket permission for automated bulk retrieval, persistent redistribution, or commercial product use. Automated live retrieval remains unverified and may require written permission or a data-vending license from NSE Data & Analytics Ltd.

### Selected Provider & Live-Integration Limitations
- Covers NSE-listed securities (`exchange = 'NSE'`); BSE-only securities require a separate BSE Bhavcopy adapter in a future task.
- Publishes unadjusted end-of-day prices (`adjustment_policy = 'unadjusted'`). Corporate-action adjustments belong to T08.
- **Fixture vs. Live Integration**: All T07 automated tests run against deterministic CSV fixtures. Fixture tests do **not** establish live NSE endpoint compatibility. ZIP extraction (`.csv.zip` UDiFF Bhavcopy archives), NSE session cookies, endpoint URL construction, retry/backoff, and live HTTP response validation remain outstanding live-integration work.

## Data Model, Queries, and Conventions

- **`market_observations`** stores normalized daily bars using `NUMERIC(18, 4)` (`Decimal`) for `open`, `high`, `low`, `close` and `BIGINT` for `volume`.
- **Units & Timezone**: `currency = 'INR'`, `price_unit = 'INR_PER_SHARE'`. `trading_date` is the IST exchange calendar date (`YYYY-MM-DD`). Retrieval timestamps (`retrieved_at`) are stored in UTC.
- **Database Constraints**:
  - `uq_market_obs_sec_date_source_adj`: unique `(security_id, trading_date, data_source_id, adjustment_policy)` for idempotent ingestion.
  - `ck_market_obs_positive_prices`: `open > 0 AND high > 0 AND low > 0 AND close > 0`.
  - `ck_market_obs_non_negative_volume`: `volume >= 0`.
  - `ck_market_obs_ohlc_high` and `ck_market_obs_ohlc_low`: `high >= max(open, close, low)` and `low <= min(open, close)`.
- **Deterministic Querying**: `GET /api/v1/market-data/ohlcv` defaults to `adjustment_policy=unadjusted` and supports optional `data_source_id` filtering; `observed_sessions` counts unique trading dates.
- **Unobserved Weekdays**: `unobserved_weekdays` lists Mon–Fri dates in `[start_date, end_date]` with no stored bar, with `holiday_calendar_applied: false` (exchange holidays are not separated from missing data until a holiday calendar is added).

## Provenance and Transaction Integrity

Every successful ingestion run persists `SourceRetrieval`, immutable `RawPayload`, `NormalizedRecord`, and `MarketObservation` rows in a single atomic database transaction. Failed provider fetches or malformed CSVs persist a `failed` `SourceRetrieval` with `error_detail`. Retrieval freshness (`is_stale`) is evaluated against `retrieved_at`, keeping historical archive `published_at` dates distinct from retrieval staleness.
