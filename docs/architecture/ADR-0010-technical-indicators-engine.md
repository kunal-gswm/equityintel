# ADR-0010: Technical Indicators Engine

Status: Accepted  
Date: 2026-12-08  
Task: T13 — Technical indicators engine

## Context

EQUITYINTEL needs deterministic historical technical indicators computed from T07 unadjusted or T08 split/bonus-adjusted OHLCV bars without look-ahead bias, missing-session fabrication, or mutation of source observations.

## Indicator Catalogue (`technicals.v1`) and Conventions

1. **Trend**:
   - `sma` (default `period=20`, `50`): simple mean of `period` closes. Warm-up: `period`.
   - `ema` (default `period=12`, `26`): initialized with SMA of first `period` closes; smoothed with $\alpha = 2 / (\text{period} + 1)$. Warm-up: `period`.
   - `macd` (default `fast_period=12`, `slow_period=26`, `signal_period=9`): $\text{MACD} = \text{EMA}_{\text{fast}} - \text{EMA}_{\text{slow}}$; signal is EMA(`signal_period`) of MACD initialized with SMA of first `signal_period` MACD values; histogram $= \text{MACD} - \text{Signal}$. Warm-up: `slow_period + signal_period - 1`.
2. **Momentum**:
   - `rsi` (default `period=14`): Wilder's smoothed RSI using initial mean gain/loss over `period` changes; subsequent smoothing $(n-1)/n$. Flat-price series ($\text{avg\_gain} = \text{avg\_loss} = 0$) returns `50.000000`; zero loss returns `100`; zero gain returns `0`. Warm-up: `period + 1`.
   - `roc` (default `period=12`): $((C_t - C_{t-n}) / C_{t-n}) \times 100$. Warm-up: `period + 1`.
3. **Volatility**:
   - `atr` (default `period=14`): True Range $\text{TR}_t = \max(H_t - L_t, |H_t - C_{t-1}|, |L_t - C_{t-1}|)$ for $t \ge 1$; Wilder's smoothed ATR initialized at mean of first `period` TRs. Warm-up: `period + 1`.
   - `bollinger_bands` (default `period=20`, `std_dev_multiplier=2`): middle = `SMA(period)`, upper/lower = $\text{middle} \pm k \cdot \sigma_{\text{pop}}$, using **population standard deviation** ($\div n$). Warm-up: `period`.
4. **Volume**:
   - `volume_sma` (default `period=20`): simple mean of `period` volumes. Warm-up: `period`.
   - `obv`: initialized at $V_0$; adds $V_t$ when $C_t > C_{t-1}$, subtracts $V_t$ when $C_t < C_{t-1}$, unchanged when $C_t = C_{t-1}$. Warm-up: `1`.

## Price-Adjustment, Missing-Data, and No-Look-Ahead Rules

- Supports `unadjusted` and `split_bonus_adjusted` only (`total_return_adjusted` is excluded for price-based technicals).
- Rejects incomplete adjusted histories (if unadjusted dates exist that are missing from `split_bonus_adjusted`) and mixed data sources.
- Uses trading-observation indexing (not calendar-day spacing) without forward-filling or fabricating missing sessions.
- Every indicator value at index $t$ uses strictly observations $[0..t]$ (zero look-ahead).
- All calculations use Python `Decimal` (including `Decimal.sqrt()` for Bollinger Bands), quantized to `0.000001` at persistence.

## Known Limitations

- Historical-only; no live streaming or intraday indicators.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
