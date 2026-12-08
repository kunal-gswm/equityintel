# ADR-0005: Corporate Actions and Adjusted Prices

Status: Accepted  
Date: 2026-12-08  
Task: T08 — Corporate actions and adjusted prices

## Context

Unadjusted daily OHLCV bars (`adjustment_policy = 'unadjusted'`) show artificial price drops and volume jumps across stock splits, bonus issues, rights issues, and cash dividends. T08 introduces normalized corporate actions and deterministic backward-adjusted price/volume series while keeping raw unadjusted observations intact.

## Supported Corporate Actions and Ratio Conventions

1. **`SPLIT`**: `ratio_numerator` = new shares ($N$), `ratio_denominator` = old shares ($D$).
   - Price factor for `trading_date < ex_date`: $f_{\text{price}} = D / N$.
   - Volume factor for `trading_date < ex_date`: $f_{\text{vol}} = N / D$.
2. **`BONUS`**: `ratio_numerator` = bonus shares ($B$), `ratio_denominator` = existing shares held ($H$).
   - Price factor for `trading_date < ex_date`: $f_{\text{price}} = H / (H + B)$.
   - Volume factor for `trading_date < ex_date`: $f_{\text{vol}} = (H + B) / H$.
3. **`DIVIDEND`**: `cash_amount` = cash dividend per share ($D_{\text{cash}}$) in `currency`.
   - Applied only under `adjustment_policy = 'total_return_adjusted'`.
   - Price factor for `trading_date < ex_date`: $f_{\text{price}} = (P_{t-1} - D_{\text{cash}}) / P_{t-1}$, where $P_{t-1}$ is the last unadjusted close strictly before `ex_date`.
   - Volume factor: $f_{\text{vol}} = 1$ (cash dividends do not alter share count).
   - **Assumptions & limitations**: Assumes gross pre-tax dividend reinvestment at $P_{t-1}$ without distinguishing ordinary vs. special dividends or withholding tax; the resulting series is **not** an after-tax investor return.
4. **`RIGHTS`**: `ratio_numerator` = rights shares ($R$), `ratio_denominator` = held shares ($H$), `offer_price` = subscription price ($P_{\text{sub}}$).
   - Theoretical Ex-Rights Price: $\text{TERP} = (H \cdot P_{t-1} + R \cdot P_{\text{sub}}) / (H + R)$.
   - Price factor for `trading_date < ex_date`: $f_{\text{price}} = \text{TERP} / P_{t-1}$.
   - Volume factor: $f_{\text{vol}} = 1$ (historical traded volume is not scaled for rights subscriptions).
   - **Guardrail**: At-the-money and out-of-the-money rights (`offer_price >= prior_close`) are rejected rather than producing an upward adjustment factor (`>= 1.0`).
5. **`OTHER`**: Stored for audit completeness; excluded from automatic adjustment and flagged if encountered.

## Adjustment Rules and Precision

- **Ex-date boundary**: Adjustments apply strictly to `trading_date < ex_date`. Observations on or after `ex_date` receive factor `1` for that action.
- **Currency consistency**: Cash-denominated actions (`DIVIDEND`, `RIGHTS`) must match the unadjusted price-series currency; mismatches are rejected without implicit FX conversion.
- **Same-day corporate actions**: When a `DIVIDEND` shares an `ex_date` with a `SPLIT` or `BONUS` without an explicit pre/post-split share basis, the `SPLIT`/`BONUS` is applied and the ambiguous `DIVIDEND` is skipped with a warning.
- **Multiple / overlapping actions**: Cumulative factors for date $t$ are the product of all applicable `verified` actions with `ex_date > t` in full `Decimal` precision, rounded (`ROUND_HALF_UP`) to `0.0001` (`NUMERIC(18, 4)`) only when persisting adjusted prices, and `ROUND_HALF_UP` to integer for adjusted volume.
- **No double-adjustment**: Adjusted series are always derived from `adjustment_policy = 'unadjusted'` `market_observations`, never from previously adjusted rows.
- **UTC & provenance separation**: Adjusted observations record `retrieved_at` in UTC, and derived adjustment `SourceRetrieval` records are tagged with `metadata_json.derived_operation = "corporate_action_adjustment"` so `/api/v1/market-data/ingestion-status` reports external provider ingestions only.

## Data Model and Provenance

- **`corporate_actions`**: Linked to `securities.id`, `data_sources.id`, `source_retrievals.id`, and `normalized_records.id`, with `uq_corp_actions_sec_ex_type` on `(security_id, ex_date, action_type)`.
- **`market_observation_adjustments`**: Links each adjusted `MarketObservation` back to its unadjusted `source_observation_id` and contributing `corporate_action_id` with exact `price_factor` and `volume_factor` (`NUMERIC(18, 10)`).
