"""Centralized technical indicator catalogue and parameter validation."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

CATALOGUE_VERSION = "technicals.v1"


@dataclass(frozen=True)
class IndicatorDefinition:
    """Declarative definition for a deterministic technical indicator."""

    indicator_id: str
    category: str
    required_inputs: tuple[str, ...]
    default_parameter_sets: tuple[dict[str, Any], ...]
    unit: str
    formula: str
    warmup_description: str


INDICATOR_CATALOGUE: tuple[IndicatorDefinition, ...] = (
    IndicatorDefinition(
        indicator_id="sma",
        category="trend",
        required_inputs=("close",),
        default_parameter_sets=({"period": 20}, {"period": 50}),
        unit="INR_PER_SHARE",
        formula="sum(close[t-n+1..t]) / n",
        warmup_description="n trading observations",
    ),
    IndicatorDefinition(
        indicator_id="ema",
        category="trend",
        required_inputs=("close",),
        default_parameter_sets=({"period": 12}, {"period": 26}),
        unit="INR_PER_SHARE",
        formula="EMA_t = (2/(n+1))*close_t + (1 - 2/(n+1))*EMA_{t-1}, seeded with SMA_n",
        warmup_description="n trading observations",
    ),
    IndicatorDefinition(
        indicator_id="macd",
        category="trend",
        required_inputs=("close",),
        default_parameter_sets=({"fast_period": 12, "slow_period": 26, "signal_period": 9},),
        unit="INR_PER_SHARE",
        formula="macd = EMA_fast - EMA_slow; signal = EMA_signal(macd); hist = macd - signal",
        warmup_description="slow_period + signal_period - 1 trading observations",
    ),
    IndicatorDefinition(
        indicator_id="rsi",
        category="momentum",
        required_inputs=("close",),
        default_parameter_sets=({"period": 14},),
        unit="points",
        formula="Wilder smoothed RSI = 100 - 100 / (1 + avg_gain / avg_loss)",
        warmup_description="period + 1 trading observations",
    ),
    IndicatorDefinition(
        indicator_id="roc",
        category="momentum",
        required_inputs=("close",),
        default_parameter_sets=({"period": 12},),
        unit="percentage",
        formula="((close_t - close_{t-n}) / close_{t-n}) * 100",
        warmup_description="period + 1 trading observations",
    ),
    IndicatorDefinition(
        indicator_id="atr",
        category="volatility",
        required_inputs=("high", "low", "close"),
        default_parameter_sets=({"period": 14},),
        unit="INR_PER_SHARE",
        formula="Wilder smoothed ATR of max(H-L, |H-prev_C|, |L-prev_C|)",
        warmup_description="period + 1 trading observations",
    ),
    IndicatorDefinition(
        indicator_id="bollinger_bands",
        category="volatility",
        required_inputs=("close",),
        default_parameter_sets=({"period": 20, "std_dev_multiplier": "2"},),
        unit="INR_PER_SHARE",
        formula="middle = SMA(n); upper/lower = middle +/- k * pop_stddev(n)",
        warmup_description="n trading observations",
    ),
    IndicatorDefinition(
        indicator_id="volume_sma",
        category="volume",
        required_inputs=("volume",),
        default_parameter_sets=({"period": 20},),
        unit="shares",
        formula="sum(volume[t-n+1..t]) / n",
        warmup_description="n trading observations",
    ),
    IndicatorDefinition(
        indicator_id="obv",
        category="volume",
        required_inputs=("close", "volume"),
        default_parameter_sets=({},),
        unit="shares",
        formula="OBV_0 = V_0; +V_t if C_t > C_{t-1}, -V_t if C_t < C_{t-1}, else 0",
        warmup_description="1 trading observation",
    ),
)

INDICATOR_BY_ID: dict[str, IndicatorDefinition] = {
    d.indicator_id: d for d in INDICATOR_CATALOGUE
}


def canonical_parameter_key(params: dict[str, Any]) -> str:
    """Return deterministic canonical string key for a parameter dictionary."""
    if not params:
        return "default"
    return ",".join(f"{k}={params[k]}" for k in sorted(params))


def validate_indicator_parameters(indicator_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize parameter dictionary for a supported indicator."""
    if indicator_id not in INDICATOR_BY_ID:
        raise ValueError(f"unsupported indicator_id: '{indicator_id}'")

    if indicator_id in ("sma", "ema", "rsi", "roc", "atr", "volume_sma"):
        period = params.get("period")
        if not isinstance(period, int) or isinstance(period, bool) or period < 1 or period > 500:
            raise ValueError(f"{indicator_id} requires integer 'period' in [1, 500]")
        return {"period": period}

    if indicator_id == "macd":
        fast = params.get("fast_period")
        slow = params.get("slow_period")
        signal = params.get("signal_period")
        for name, val in (("fast_period", fast), ("slow_period", slow), ("signal_period", signal)):
            if not isinstance(val, int) or isinstance(val, bool) or val < 1 or val > 500:
                raise ValueError(f"macd requires integer '{name}' in [1, 500]")
        if fast >= slow:  # type: ignore[operator]
            raise ValueError("macd requires fast_period < slow_period")
        return {"fast_period": fast, "slow_period": slow, "signal_period": signal}

    if indicator_id == "bollinger_bands":
        period = params.get("period")
        if not isinstance(period, int) or isinstance(period, bool) or period < 2 or period > 500:
            raise ValueError("bollinger_bands requires integer 'period' in [2, 500]")
        raw_mult = params.get("std_dev_multiplier")
        if raw_mult is None:
            raise ValueError("bollinger_bands requires 'std_dev_multiplier' > 0")
        try:
            mult = Decimal(str(raw_mult))
        except InvalidOperation as exc:
            raise ValueError("std_dev_multiplier must be a valid decimal") from exc
        if mult <= 0 or mult > Decimal("10"):
            raise ValueError("std_dev_multiplier must be in (0, 10]")
        return {"period": period, "std_dev_multiplier": str(mult.normalize())}

    if indicator_id == "obv":
        if params:
            raise ValueError("obv takes no parameters")
        return {}

    raise ValueError(f"unsupported indicator_id: '{indicator_id}'")
