"""Trend Surge, a reimplementation of GapAlgo's published rules.

The TradingView script "GapAlgo Trend Surge" by grahamtrading
(https://www.tradingview.com/script/cqFw3vs5-GapAlgo-Trend-Surge/) does not
publish its Pine source. The page describes the rules; this module follows
that description and is not a line-for-line copy of the closed script.

separation = (fast EMA - slow EMA) / close * 100
A trend is confirmed only when abs(separation) is greater than
ChopSensitivity times the 100-bar average of abs(separation).
Bullish: confirmed, fast above slow, and the slow EMA higher than it was
`slope_bars` ago. Bearish is the mirror. Anything else is chop.
Strength is abs(separation) scaled to 0..1 inside its own 200-bar range.
"""

from __future__ import annotations

import math

import numpy as np

from bot.indicators import ema, sma


def trend_surge(
    close: np.ndarray,
    *,
    fast: int = 21,
    slow: int = 55,
    slope_bars: int = 3,
    chop_sensitivity: float = 1.0,
    chop_lookback: int = 100,
    strength_lookback: int = 200,
) -> dict[str, np.ndarray]:
    n = len(close)
    fast_ema = ema(close, fast)
    slow_ema = ema(close, slow)
    separation = np.full(n, np.nan)
    for i in range(n):
        price = float(close[i])
        if price > 0 and np.isfinite(fast_ema[i]) and np.isfinite(slow_ema[i]):
            separation[i] = (fast_ema[i] - slow_ema[i]) / price * 100.0
    abs_sep = np.abs(separation)
    baseline = sma(abs_sep, chop_lookback)
    state = np.array(["chop"] * n, dtype=object)
    strength = np.full(n, np.nan)
    for i in range(n):
        if not np.isfinite(separation[i]) or not np.isfinite(baseline[i]):
            continue
        confirmed = abs_sep[i] > float(chop_sensitivity) * baseline[i] and baseline[i] > 0
        rising = False
        falling = False
        if slope_bars > 0 and i >= slope_bars and np.isfinite(slow_ema[i]) and np.isfinite(slow_ema[i - slope_bars]):
            rising = slow_ema[i] > slow_ema[i - slope_bars]
            falling = slow_ema[i] < slow_ema[i - slope_bars]
        if confirmed and fast_ema[i] > slow_ema[i] and rising:
            state[i] = "bullish"
        elif confirmed and fast_ema[i] < slow_ema[i] and falling:
            state[i] = "bearish"
        else:
            state[i] = "chop"
        if i + 1 >= strength_lookback and np.isfinite(abs_sep[i - strength_lookback + 1 : i + 1]).all():
            window = abs_sep[i - strength_lookback + 1 : i + 1]
            lo = float(np.min(window))
            hi = float(np.max(window))
            strength[i] = 0.0 if math.isclose(hi, lo) else (float(abs_sep[i]) - lo) / (hi - lo)
    return {
        "fast_ema": fast_ema,
        "slow_ema": slow_ema,
        "separation": separation,
        "state": state,
        "strength": strength,
    }


def ribbon(close: np.ndarray, lengths: list[int]) -> list[np.ndarray]:
    return [ema(close, int(length)) for length in lengths]
