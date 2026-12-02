"""Causal display indicators; the analysis engine's EMA20/ATR14 stay unchanged.

Every output is oldest-first and has the same length as ``frame.bars``.
EMA uses this project's SMA seed, BOLL uses population standard deviation,
RSI uses Wilder smoothing, and the MACD histogram is 2 * (DIF - DEA).
KDJ starts K/D at 50 after a complete RSV window. A flat RSV window is neutral
50; J is not clipped. VWAP is HLC3 weighted by volume, anchored at the oldest
loaded candle, NOT at a guessed exchange-session boundary. With no cumulative
volume it remains NaN. A forming candle, if supplied, is a live provisional
point; no earlier point depends on it.

Formula references (independent implementations, no vendor code copied):
https://support.futunn.com/en/topic149/ (KDJ)
https://support.futunn.com/en/topic253/ (BOLL)
https://www.tradingview.com/support/solutions/43000502338-relative-strength-index-rsi/
https://www.tradingview.com/support/solutions/43000502018-volume-weighted-average-price-vwap/
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from numbers import Integral
from typing import TYPE_CHECKING

import numpy as np

from pa_agent.indicators.atr import atr_full
from pa_agent.indicators.ema import ema_full

if TYPE_CHECKING:
    from pa_agent.data.base import KlineFrame


DEFAULT_CHART_PARAMETERS = {
    "ma_periods": (5, 10, 20, 60),
    "ema_periods": (12, 26, 60),
    "boll_period": 20,
    "boll_std": 2.0,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "rsi_period": 14,
    "kdj_period": 9,
    "k_smooth": 3,
    "d_smooth": 3,
    "atr_period": 14,
}


def _period(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral) or not 1 <= value <= 1000:
        raise ValueError(f"{name} 周期须为 1–1000 的整数。")
    return int(value)


def _parameters(parameters: Mapping | None) -> dict:
    options = {**DEFAULT_CHART_PARAMETERS, **(parameters or {})}
    for group in ("ma_periods", "ema_periods"):
        values = options[group]
        if (
            isinstance(values, (str, bytes))
            or not isinstance(values, Sequence)
            or not 1 <= len(values) <= 8
        ):
            raise ValueError("MA/EMA 周期组须包含 1–8 个周期。")
        options[group] = tuple(dict.fromkeys(_period(value, group) for value in values))
    for key in (
        "boll_period",
        "macd_fast",
        "macd_slow",
        "macd_signal",
        "rsi_period",
        "kdj_period",
        "k_smooth",
        "d_smooth",
        "atr_period",
    ):
        options[key] = _period(options[key], key)
    if options["macd_fast"] >= options["macd_slow"]:
        raise ValueError("MACD 快线周期须小于慢线周期。")
    deviation = float(options["boll_std"])
    if not np.isfinite(deviation) or deviation <= 0:
        raise ValueError("BOLL 标准差倍数须为正的有限数值。")
    options["boll_std"] = deviation
    return options


def _rolling(values: np.ndarray, period: int, operation: str) -> np.ndarray:
    result = np.full(len(values), np.nan)
    if len(values) < period:
        return result
    windows = np.lib.stride_tricks.sliding_window_view(values, period)
    # Centered-window std avoids cancellation from E[x²] - E[x]² on high-priced
    # instruments with a small tick size. Only trailing windows are supplied.
    if operation == "std":
        result[period - 1 :] = windows.std(axis=1, ddof=0)
    elif operation == "min":
        result[period - 1 :] = windows.min(axis=1)
    elif operation == "max":
        result[period - 1 :] = windows.max(axis=1)
    else:
        result[period - 1 :] = windows.mean(axis=1)
    return result


def _rsi(closes: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return result
    changes = np.diff(closes)
    gains = np.maximum(changes, 0)
    losses = np.maximum(-changes, 0)
    average_gain = float(gains[:period].mean())
    average_loss = float(losses[:period].mean())
    for index in range(period, len(closes)):
        if index > period:
            average_gain = (average_gain * (period - 1) + gains[index - 1]) / period
            average_loss = (average_loss * (period - 1) + losses[index - 1]) / period
        total = average_gain + average_loss
        result[index] = 100 * average_gain / total if total > 0 else 50.0
    return result


def _kdj(highs, lows, closes, period, k_smooth, d_smooth):
    lowest = _rolling(lows, period, "min")
    highest = _rolling(highs, period, "max")
    k_line = np.full(len(closes), np.nan)
    d_line = np.full(len(closes), np.nan)
    previous_k = previous_d = 50.0
    for index in range(period - 1, len(closes)):
        span = highest[index] - lowest[index]
        rsv = 100 * (closes[index] - lowest[index]) / span if span > 0 else 50.0
        previous_k += (rsv - previous_k) / k_smooth
        previous_d += (previous_k - previous_d) / d_smooth
        k_line[index] = previous_k
        d_line[index] = previous_d
    return k_line, d_line, 3 * k_line - 2 * d_line


def compute_chart_indicators(
    frame: KlineFrame, parameters: Mapping | None = None
) -> dict[str, np.ndarray]:
    """Calculate display-only indicators from one immutable, newest-first frame.

    Custom MA/EMA groups produce ``ma{period}`` / ``ema{period}`` keys. EMA20
    (when requested) and default ATR14 reuse the frame's existing prewarmed
    analysis values. Other periods use only the history present in this frame.
    """
    options = _parameters(parameters)
    bars = frame.bars[::-1]
    count = len(bars)
    highs = np.fromiter((bar.high for bar in bars), dtype=float, count=count)
    lows = np.fromiter((bar.low for bar in bars), dtype=float, count=count)
    closes = np.fromiter((bar.close for bar in bars), dtype=float, count=count)
    volume = np.fromiter((bar.volume for bar in bars), dtype=float, count=count)
    output = {f"ma{period}": _rolling(closes, period, "mean") for period in options["ma_periods"]}
    ema_cache = {}
    for period in dict.fromkeys(
        (*options["ema_periods"], options["macd_fast"], options["macd_slow"])
    ):
        ema_cache[period] = np.asarray(ema_full(closes.tolist(), period), dtype=float)
    output.update(
        {
            f"ema{period}": (
                np.asarray(frame.indicators.ema20[::-1], dtype=float)
                if period == 20
                else ema_cache[period]
            )
            for period in options["ema_periods"]
        }
    )

    middle = _rolling(closes, options["boll_period"], "mean")
    deviation = _rolling(closes, options["boll_period"], "std") * options["boll_std"]
    output.update(
        boll_mid=middle,
        boll_upper=middle + deviation,
        boll_lower=middle - deviation,
        volume=volume,
        volume_ma5=_rolling(volume, 5, "mean"),
        volume_ma10=_rolling(volume, 10, "mean"),
    )

    difference = ema_cache[options["macd_fast"]] - ema_cache[options["macd_slow"]]
    signal = np.full(count, np.nan)
    signal_start = options["macd_slow"] - 1
    if signal_start < count:
        signal[signal_start:] = ema_full(difference[signal_start:].tolist(), options["macd_signal"])
    output.update(
        macd_dif=difference,
        macd_dea=signal,
        macd_hist=2 * (difference - signal),
        rsi=_rsi(closes, options["rsi_period"]),
    )

    output["k"], output["d"], output["j"] = _kdj(
        highs, lows, closes, options["kdj_period"], options["k_smooth"], options["d_smooth"]
    )
    output["atr"] = (
        np.asarray(frame.indicators.atr14[::-1], dtype=float)
        if options["atr_period"] == 14
        else np.asarray(
            atr_full(highs.tolist(), lows.tolist(), closes.tolist(), options["atr_period"]),
            dtype=float,
        )
    )
    cumulative_volume = np.cumsum(volume)
    numerator = np.cumsum((highs + lows + closes) / 3 * volume)
    vwap = np.full(count, np.nan)
    np.divide(numerator, cumulative_volume, out=vwap, where=cumulative_volume > 0)
    output["vwap"] = vwap
    return output
