"""Deterministic historical technical-indicator calculation engine."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.market_data.models import MarketObservation
from app.securities.models import Security
from app.securities.service import NotFoundError, ValidationDomainError
from app.technicals.catalogue import (
    CATALOGUE_VERSION,
    INDICATOR_BY_ID,
    INDICATOR_CATALOGUE,
    canonical_parameter_key,
    validate_indicator_parameters,
)
from app.technicals.models import TechnicalIndicatorResult
from app.technicals.schemas import TechnicalCalculateRequest

_QUANT = Decimal("0.000001")
_TWO = Decimal("2")
_FIFTY = Decimal("50")
_HUNDRED = Decimal("100")


def _q(val: Decimal) -> Decimal:
    return val.quantize(_QUANT, rounding=ROUND_HALF_UP)


def _compute_ema_series(values: list[Decimal], period: int) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(values)
    if len(values) < period:
        return out
    alpha = _TWO / Decimal(period + 1)
    one_minus = Decimal("1") - alpha
    ema = sum(values[:period], Decimal("0")) / Decimal(period)
    out[period - 1] = ema
    for idx in range(period, len(values)):
        ema = alpha * values[idx] + one_minus * ema
        out[idx] = ema
    return out


def _evaluate_indicator_series(
    indicator_id: str,
    params: dict[str, Any],
    bars: list[MarketObservation],
) -> list[tuple[Decimal | None, dict[str, Any] | None, str, str | None]]:
    """Compute (value, components_json, status, explanation) per bar with zero look-ahead."""
    closes = [b.close for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    volumes = [Decimal(b.volume) for b in bars]
    n_bars = len(bars)

    if indicator_id == "sma":
        p = params["period"]
        res = []
        for idx in range(n_bars):
            if idx < p - 1:
                res.append((None, None, "insufficient_data", f"requires {p} observations"))
            else:
                val = _q(sum(closes[idx - p + 1 : idx + 1], Decimal("0")) / Decimal(p))
                res.append((val, None, "calculated", None))
        return res

    if indicator_id == "ema":
        p = params["period"]
        emas = _compute_ema_series(closes, p)
        return [
            (
                None,
                None,
                "insufficient_data",
                f"requires {p} observations",
            )
            if e is None
            else (_q(e), None, "calculated", None)
            for e in emas
        ]

    if indicator_id == "macd":
        fast_p = params["fast_period"]
        slow_p = params["slow_period"]
        sig_p = params["signal_period"]
        ema_fast = _compute_ema_series(closes, fast_p)
        ema_slow = _compute_ema_series(closes, slow_p)
        macd_vals: list[Decimal | None] = [
            (ema_fast[i] - ema_slow[i])  # type: ignore[operator]
            if (ema_fast[i] is not None and ema_slow[i] is not None)
            else None
            for i in range(n_bars)
        ]
        non_null_macd = [m for m in macd_vals if m is not None]
        sig_series = _compute_ema_series(non_null_macd, sig_p)
        offset = slow_p - 1

        res = []
        for idx in range(n_bars):
            m_val = macd_vals[idx]
            if m_val is None:
                res.append(
                    (
                        None,
                        None,
                        "insufficient_data",
                        f"requires {slow_p + sig_p - 1} observations",
                    )
                )
                continue
            s_val = sig_series[idx - offset]
            if s_val is None:
                res.append(
                    (
                        None,
                        {"macd_line": str(_q(m_val)), "signal_line": None, "histogram": None},
                        "insufficient_data",
                        f"requires {slow_p + sig_p - 1} observations for signal line",
                    )
                )
                continue
            hist = m_val - s_val
            res.append(
                (
                    None,
                    {
                        "macd_line": str(_q(m_val)),
                        "signal_line": str(_q(s_val)),
                        "histogram": str(_q(hist)),
                    },
                    "calculated",
                    None,
                )
            )
        return res

    if indicator_id == "rsi":
        p = params["period"]
        res = []
        avg_gain = Decimal("0")
        avg_loss = Decimal("0")
        for idx in range(n_bars):
            if idx < p:
                res.append((None, None, "insufficient_data", f"requires {p + 1} observations"))
                continue
            if idx == p:
                gains = [max(closes[i] - closes[i - 1], Decimal("0")) for i in range(1, p + 1)]
                losses = [max(closes[i - 1] - closes[i], Decimal("0")) for i in range(1, p + 1)]
                avg_gain = sum(gains, Decimal("0")) / Decimal(p)
                avg_loss = sum(losses, Decimal("0")) / Decimal(p)
            else:
                delta = closes[idx] - closes[idx - 1]
                gain = max(delta, Decimal("0"))
                loss = max(-delta, Decimal("0"))
                avg_gain = (avg_gain * Decimal(p - 1) + gain) / Decimal(p)
                avg_loss = (avg_loss * Decimal(p - 1) + loss) / Decimal(p)

            if avg_gain == 0 and avg_loss == 0:
                rsi_val = _FIFTY
                note = "flat price series; RSI set to 50"
            elif avg_loss == 0:
                rsi_val = _HUNDRED
                note = None
            elif avg_gain == 0:
                rsi_val = Decimal("0")
                note = None
            else:
                rs = avg_gain / avg_loss
                rsi_val = _HUNDRED - (_HUNDRED / (Decimal("1") + rs))
                note = None
            res.append((_q(rsi_val), None, "calculated", note))
        return res

    if indicator_id == "roc":
        p = params["period"]
        res = []
        for idx in range(n_bars):
            if idx < p:
                res.append((None, None, "insufficient_data", f"requires {p + 1} observations"))
            elif closes[idx - p] == 0:
                res.append((None, None, "not_calculable", "base close price is zero"))
            else:
                roc_val = ((closes[idx] - closes[idx - p]) / closes[idx - p]) * _HUNDRED
                res.append((_q(roc_val), None, "calculated", None))
        return res

    if indicator_id == "atr":
        p = params["period"]
        res = []
        atr = Decimal("0")
        trs: list[Decimal] = [Decimal("0")]
        for i in range(1, n_bars):
            tr = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
            trs.append(tr)
        for idx in range(n_bars):
            if idx < p:
                res.append((None, None, "insufficient_data", f"requires {p + 1} observations"))
                continue
            if idx == p:
                atr = sum(trs[1 : p + 1], Decimal("0")) / Decimal(p)
            else:
                atr = (atr * Decimal(p - 1) + trs[idx]) / Decimal(p)
            res.append((_q(atr), None, "calculated", None))
        return res

    if indicator_id == "bollinger_bands":
        p = params["period"]
        mult = Decimal(params["std_dev_multiplier"])
        res = []
        for idx in range(n_bars):
            if idx < p - 1:
                res.append((None, None, "insufficient_data", f"requires {p} observations"))
                continue
            window = closes[idx - p + 1 : idx + 1]
            mid = sum(window, Decimal("0")) / Decimal(p)
            variance = sum(((c - mid) ** 2 for c in window), Decimal("0")) / Decimal(p)
            std_dev = variance.sqrt()
            upper = mid + mult * std_dev
            lower = mid - mult * std_dev
            res.append(
                (
                    None,
                    {
                        "middle": str(_q(mid)),
                        "upper": str(_q(upper)),
                        "lower": str(_q(lower)),
                    },
                    "calculated",
                    None,
                )
            )
        return res

    if indicator_id == "volume_sma":
        p = params["period"]
        res = []
        for idx in range(n_bars):
            if idx < p - 1:
                res.append((None, None, "insufficient_data", f"requires {p} observations"))
            else:
                val = _q(sum(volumes[idx - p + 1 : idx + 1], Decimal("0")) / Decimal(p))
                res.append((val, None, "calculated", None))
        return res

    if indicator_id == "obv":
        res = []
        obv = Decimal("0")
        for idx in range(n_bars):
            if idx == 0:
                obv = volumes[0]
            elif closes[idx] > closes[idx - 1]:
                obv += volumes[idx]
            elif closes[idx] < closes[idx - 1]:
                obv -= volumes[idx]
            res.append((_q(obv), None, "calculated", None))
        return res

    raise ValueError(f"unhandled indicator_id: {indicator_id}")


def _validate_bars(bars: list[MarketObservation]) -> None:
    for b in bars:
        if b.open <= 0 or b.high <= 0 or b.low <= 0 or b.close <= 0 or b.volume < 0:
            raise ValidationDomainError(f"invalid OHLCV values on {b.trading_date}")
        if b.high < max(b.open, b.close, b.low) or b.low > min(b.open, b.close):
            raise ValidationDomainError(f"invalid OHLC relationship on {b.trading_date}")


def calculate_indicators(
    db: Session,
    security_id: UUID,
    payload: TechnicalCalculateRequest,
) -> list[TechnicalIndicatorResult]:
    """Calculate technical indicators for a security over requested or full history."""
    if db.get(Security, security_id) is None:
        raise NotFoundError(f"security {security_id} not found")

    stmt = (
        select(MarketObservation)
        .where(
            MarketObservation.security_id == security_id,
            MarketObservation.adjustment_policy == payload.adjustment_policy,
        )
        .order_by(MarketObservation.trading_date.asc())
    )
    if payload.data_source_id is not None:
        stmt = stmt.where(MarketObservation.data_source_id == payload.data_source_id)
    if payload.start_date is not None:
        stmt = stmt.where(MarketObservation.trading_date >= payload.start_date)
    if payload.end_date is not None:
        stmt = stmt.where(MarketObservation.trading_date <= payload.end_date)

    bars = list(db.scalars(stmt).all())
    if not bars:
        raise NotFoundError(
            f"no {payload.adjustment_policy} observations found for security {security_id}"
        )

    source_ids = {b.data_source_id for b in bars}
    if len(source_ids) > 1:
        raise ValidationDomainError(
            "multiple data sources present; specify data_source_id to avoid mixing sources"
        )
    data_source_id = next(iter(source_ids))

    if payload.adjustment_policy == "split_bonus_adjusted":
        raw_stmt = select(MarketObservation.trading_date).where(
            MarketObservation.security_id == security_id,
            MarketObservation.data_source_id == data_source_id,
            MarketObservation.adjustment_policy == "unadjusted",
        )
        if payload.start_date is not None:
            raw_stmt = raw_stmt.where(MarketObservation.trading_date >= payload.start_date)
        if payload.end_date is not None:
            raw_stmt = raw_stmt.where(MarketObservation.trading_date <= payload.end_date)
        raw_dates = set(db.scalars(raw_stmt).all())
        adj_dates = {b.trading_date for b in bars}
        missing_adj = sorted(raw_dates - adj_dates)
        if missing_adj:
            raise ValidationDomainError(
                f"incomplete split_bonus_adjusted history: missing adjusted bars on "
                f"{missing_adj[0]} (count={len(missing_adj)})"
            )

    _validate_bars(bars)

    specs: list[tuple[str, dict[str, Any]]] = []
    if payload.indicators is not None:
        for spec in payload.indicators:
            try:
                norm_params = validate_indicator_parameters(spec.indicator_id, spec.parameters)
            except ValueError as exc:
                raise ValidationDomainError(str(exc)) from exc
            specs.append((spec.indicator_id, norm_params))
    else:
        for defn in INDICATOR_CATALOGUE:
            for p_set in defn.default_parameter_sets:
                specs.append((defn.indicator_id, dict(p_set)))

    input_start = bars[0].trading_date
    input_end = bars[-1].trading_date
    retrieval_refs = {
        "retrieval_ids": sorted({str(b.retrieval_id) for b in bars}),
    }
    calculated_at = datetime.now(UTC)

    results: list[TechnicalIndicatorResult] = []
    for ind_id, norm_params in specs:
        param_key = canonical_parameter_key(norm_params)
        unit = INDICATOR_BY_ID[ind_id].unit
        series_out = _evaluate_indicator_series(ind_id, norm_params, bars)

        db.execute(
            delete(TechnicalIndicatorResult).where(
                TechnicalIndicatorResult.security_id == security_id,
                TechnicalIndicatorResult.indicator_id == ind_id,
                TechnicalIndicatorResult.parameter_key == param_key,
                TechnicalIndicatorResult.adjustment_policy == payload.adjustment_policy,
                TechnicalIndicatorResult.trading_date >= input_start,
                TechnicalIndicatorResult.trading_date <= input_end,
            )
        )

        for bar, (val, comps, status, note) in zip(bars, series_out, strict=True):
            results.append(
                TechnicalIndicatorResult(
                    security_id=security_id,
                    data_source_id=data_source_id,
                    trading_date=bar.trading_date,
                    indicator_id=ind_id,
                    parameter_key=param_key,
                    parameters_json=norm_params,
                    adjustment_policy=payload.adjustment_policy,
                    value=val,
                    components_json=comps,
                    status=status,
                    unit=unit,
                    input_start_date=input_start,
                    input_end_date=input_end,
                    observation_count=len(bars),
                    retrieval_refs_json=retrieval_refs,
                    catalogue_version=CATALOGUE_VERSION,
                    explanation=note,
                    calculated_at=calculated_at,
                )
            )

    for res in results:
        db.add(res)
    db.commit()
    for res in results:
        db.refresh(res)
    return results


def query_indicator_history(
    db: Session,
    security_id: UUID,
    indicator_id: str,
    start_date: date | None = None,
    end_date: date | None = None,
    parameter_key: str | None = None,
    adjustment_policy: str = "unadjusted",
    limit: int = 200,
    offset: int = 0,
) -> list[TechnicalIndicatorResult]:
    """Query stored technical indicator history for a security and indicator."""
    if start_date and end_date and end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")
    if db.get(Security, security_id) is None:
        raise NotFoundError(f"security {security_id} not found")

    stmt = (
        select(TechnicalIndicatorResult)
        .where(
            TechnicalIndicatorResult.security_id == security_id,
            TechnicalIndicatorResult.indicator_id == indicator_id,
            TechnicalIndicatorResult.adjustment_policy == adjustment_policy,
        )
        .order_by(TechnicalIndicatorResult.trading_date.asc())
    )
    if start_date is not None:
        stmt = stmt.where(TechnicalIndicatorResult.trading_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(TechnicalIndicatorResult.trading_date <= end_date)
    if parameter_key is not None:
        stmt = stmt.where(TechnicalIndicatorResult.parameter_key == parameter_key)

    return list(db.scalars(stmt.limit(limit).offset(offset)).all())
