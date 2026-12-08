# ADR-0004: Historical Market Data Ingestion

Status: Accepted  
Date: 2026-12-08  
Task: T07 — Historical market data ingestion

## Context

EQUITYINTEL needs daily historical OHLCV ingestion for NSE/BSE securities with strict provenance, unit clarity, OHLC validation, duplicate detection, and no fabrication of missing sessions.

## Provider Selection and Licensing Assessment

| Candidate | Coverage | Licensing / Terms | Decision |
| :--- | :--- | :--- | :--- |
| **NSE Official EOD Bhavcopy / Historical CSV** | NSE equities (`EQ`, `BE`, etc.) | Publicly disseminated under SEBI guidelines for non-commercial research and personal analysis; commercial redistribution requires NSE Data & Analytics Ltd. license (`licensing_status = 'restricted'`). | **Selected** |
| Yahoo Finance (`yfinance`) | NSE/BSE (unofficial) | Undocumented endpoints; Yahoo ToS prohibits automated scraping and commercial use; no exchange redistribution rights. | Rejected |
| Broker APIs (Upstox / DhanHQ) | NSE/BSE | Requires individual demat/broker account credentials; redistribution prohibited. | Deferred |
| Twelve Data | Global + NSE/BSE | Free tier delays or restricts Indian exchange data; commercial use prohibited on free tier. | Deferred |

### Selected Provider Limitations
- Covers NSE-listed securities (`exchange = 'NSE'`); BSE-only securities require a separate BSE Bhavcopy adapter in a future task.
- Publishes unadjusted end-of-day prices (`adjustment_policy = 'unadjusted'`). Corporate-action adjustments belong to T08.
- NSE archive endpoints may enforce HTTP header checks or rate limits during live fetches.

## Data Model and Conventions

- **`market_observations`** stores normalized daily bars using `NUMERIC(18, 4)` (`Decimal`) for `open`, `high`, `low`, `close` and `BIGINT` for `volume`.
- **Units & Timezone**: `currency = 'INR'`, `price_unit = 'INR_PER_SHARE'`. `trading_date` is the IST exchange calendar date (`YYYY-MM-DD`). Retrieval timestamps (`retrieved_at`) are stored in UTC.
- **Database Constraints**:
  - `uq_market_obs_sec_date_source_adj`: unique `(security_id, trading_date, data_source_id, adjustment_policy)` for idempotent ingestion.
  - `ck_market_obs_positive_prices`: `open > 0 AND high > 0 AND low > 0 AND close > 0`.
  - `ck_market_obs_non_negative_volume`: `volume >= 0`.
  - `ck_market_obs_ohlc_high` and `ck_market_obs_ohlc_low`: `high >= max(open, close, low)` and `low <= min(open, close)`.

## Provenance Integration

Every ingestion run creates a `SourceRetrieval` and immutable `RawPayload` (for raw provider CSV) and `NormalizedRecord` entries via the T06 provenance layer before inserting `market_observations`. Failed provider fetches are recorded as `retrieval_status = 'failed'` with `error_detail`. Missing trading sessions are never interpolated or filled with zero.
