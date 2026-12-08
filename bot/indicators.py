"""AlphaTrend and the moving averages the strategy uses.

AlphaTrend follows the published Kivanc Ozbilgic rules:

* ATR(period) builds a band. The lower band is low - ATR * coefficient.
  The upper band is high + ATR * coefficient.
* When MFI (or RSI, if you choose it) is 50 or higher, the line ratchets
  upward: it is the lower band, but it is not allowed to fall.
* When the oscillator is below 50, the line ratchets downward: it is the
  upper band, but it is not allowed to rise.
* The first value uses 0 where a previous value does not exist, matching
  Pine's nz().
* BUY when AlphaTrend crosses above its value from two closed bars ago.
  SELL when it crosses below that lagged value.

Signals during the warm-up bars are forced off. ATR uses Wilder's RMA.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def wilder_rma(values: np.ndarray, period: int) -> np.ndarray:
    """Wilder moving average. The seed is a simple average of the first `period` finite samples."""
    out = np.full(len(values), np.nan, dtype=float)
    if period <= 0:
        return out
    count = 0
    acc = 0.0
    started = False
    prev = np.nan
    for i, raw in enumerate(values):
        v = float(raw)
        if not np.isfinite(v):
            if started:
                started = False
                prev = np.nan
            count = 0
            acc = 0.0
            continue
        if not started:
            count += 1
            acc += v
            if count == period:
                prev = acc / period
                out[i] = prev
                started = True
        else:
            prev = (prev * (period - 1) + v) / period
            out[i] = prev
    return out


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    prev = np.empty_like(close, dtype=float)
    prev[0] = np.nan
    prev[1:] = close[:-1]
    spans = np.vstack(
        [
            high - low,
            np.abs(high - prev),
            np.abs(low - prev),
        ]
    )
    tr = np.nanmax(spans, axis=0)
    tr[0] = np.nan
    return tr


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int) -> np.ndarray:
    return wilder_rma(true_range(high, low, close), period)


def rsi(close: np.ndarray, period: int) -> np.ndarray:
    delta = np.empty_like(close, dtype=float)
    delta[0] = np.nan
    delta[1:] = close[1:] - close[:-1]
    gain = np.where(np.isnan(delta), np.nan, np.maximum(delta, 0.0))
    loss = np.where(np.isnan(delta), np.nan, np.maximum(-delta, 0.0))
    avg_gain = wilder_rma(gain, period)
    avg_loss = wilder_rma(loss, period)
    out = np.full(len(close), np.nan, dtype=float)
    both_zero = (avg_gain == 0) & (avg_loss == 0)
    gain_only = (avg_loss == 0) & (avg_gain > 0)
    loss_only = (avg_gain == 0) & (avg_loss > 0)
    valid = (avg_gain > 0) & (avg_loss > 0)
    out[valid] = 100.0 - (100.0 / (1.0 + avg_gain[valid] / avg_loss[valid]))
    out[gain_only] = 100.0
    out[loss_only] = 0.0
    out[both_zero] = 50.0
    return out


def mfi(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    period: int,
) -> np.ndarray:
    typical = (high + low + close) / 3.0
    raw = typical * volume
    prev = np.empty_like(typical)
    prev[0] = np.nan
    prev[1:] = typical[:-1]
    pos = np.where(typical > prev, raw, 0.0)
    neg = np.where(typical < prev, raw, 0.0)
    pos[0] = np.nan
    neg[0] = np.nan
    pos_sum = _rolling_sum(pos, period)
    neg_sum = _rolling_sum(neg, period)
    out = np.full(len(close), np.nan, dtype=float)
    both_zero = (pos_sum == 0) & (neg_sum == 0)
    pos_only = (neg_sum == 0) & (pos_sum > 0)
    valid = neg_sum > 0
    out[valid] = 100.0 - (100.0 / (1.0 + pos_sum[valid] / neg_sum[valid]))
    out[pos_only] = 100.0
    out[both_zero] = 50.0
    return out


def _rolling_sum(values: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(values), np.nan, dtype=float)
    if period <= 0:
        return out
    for i in range(period - 1, len(values)):
        window = values[i - period + 1 : i + 1]
        if np.isnan(window).any():
            continue
        out[i] = float(window.sum())
    return out


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """EMA seeded with a simple average, alpha = 2 / (period + 1)."""
    out = np.full(len(values), np.nan, dtype=float)
    if period <= 0 or len(values) < period:
        return out
    out[period - 1] = float(np.mean(values[:period]))
    alpha = 2.0 / (period + 1.0)
    for i in range(period, len(values)):
        out[i] = alpha * float(values[i]) + (1.0 - alpha) * out[i - 1]
    return out


def sma(values: np.ndarray, period: int) -> np.ndarray:
    return _rolling_sum(values, period) / period if period else np.full(len(values), np.nan)


def alphatrend_from_bands(
    up: np.ndarray,
    down: np.ndarray,
    oscillator: np.ndarray,
) -> np.ndarray:
    """Ratchet the AlphaTrend line. Index 0 is 0, matching nz(previous)."""
    at = np.zeros(len(up), dtype=float)
    for i in range(1, len(up)):
        prev = at[i - 1]
        if not np.isfinite(oscillator[i]) or not np.isfinite(up[i]) or not np.isfinite(down[i]):
            at[i] = prev
            continue
        if oscillator[i] >= 50.0:
            at[i] = prev if up[i] < prev else up[i]
        else:
            at[i] = prev if down[i] > prev else down[i]
    return at


def crossover_signals(at: np.ndarray, warmup: int) -> np.ndarray:
    """1 = BUY cross, -1 = SELL cross, 0 = none. Nothing fires before `warmup`."""
    sig = np.zeros(len(at), dtype=int)
    start = max(3, int(warmup))
    for i in range(start, len(at)):
        if at[i] > at[i - 2] and at[i - 1] <= at[i - 3]:
            sig[i] = 1
        elif at[i] < at[i - 2] and at[i - 1] >= at[i - 3]:
            sig[i] = -1
    return sig


def add_indicators(
    frame: pd.DataFrame,
    *,
    period: int,
    coeff: float,
    use_rsi: bool,
    ema_period: int,
    volume_period: int,
    warmup: int,
) -> pd.DataFrame:
    """Return a copy with atr, at, oscillator, ema, vol_sma, and signal columns."""
    out = frame.copy()
    high = out["high"].to_numpy(dtype=float)
    low = out["low"].to_numpy(dtype=float)
    close = out["close"].to_numpy(dtype=float)
    volume = out["volume"].to_numpy(dtype=float)
    atr_values = atr(high, low, close, period)
    if use_rsi or volume.size == 0 or float(np.nansum(np.abs(volume))) == 0.0:
        osc = rsi(close, period)
    else:
        osc = mfi(high, low, close, volume, period)
    up = low - atr_values * coeff
    down = high + atr_values * coeff
    at = alphatrend_from_bands(up, down, osc)
    signal = crossover_signals(at, warmup)
    # A cross is not tradable until ATR and the oscillator exist.
    not_ready = ~np.isfinite(atr_values) | ~np.isfinite(osc)
    signal[not_ready] = 0
    out["atr"] = atr_values
    out["oscillator"] = osc
    out["at"] = at
    out["ema"] = ema(close, ema_period)
    out["vol_sma"] = sma(volume, volume_period)
    out["signal"] = signal
    return out
