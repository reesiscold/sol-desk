import numpy as np

from bot.indicators import alphatrend_from_bands, atr, crossover_signals, rsi, wilder_rma


def test_wilder_rma_is_flat_on_a_constant():
    values = np.array([np.nan, 2, 2, 2, 2, 2], dtype=float)
    out = wilder_rma(values, 3)
    assert np.isnan(out[0])
    assert out[3] == 2
    assert out[-1] == 2


def test_rsi_stays_in_range():
    close = np.linspace(100, 130, 40)
    values = rsi(close, 14)
    finite = values[np.isfinite(values)]
    assert finite.size > 0
    assert finite.min() >= 0
    assert finite.max() <= 100


def test_atr_is_positive_on_a_range():
    high = np.array([10, 12, 11, 13, 12, 14], dtype=float)
    low = high - 1
    close = high - 0.4
    values = atr(high, low, close, 3)
    assert np.nanmax(values) > 0


def test_alphatrend_ratchet_up_does_not_fall():
    up = np.array([0, 2, 3, 2, 4], dtype=float)
    down = np.array([9, 9, 9, 9, 9], dtype=float)
    osc = np.array([60, 60, 60, 60, 60], dtype=float)
    at = alphatrend_from_bands(up, down, osc)
    assert list(at) == [0, 2, 3, 3, 4]


def test_alphatrend_ratchet_down_does_not_rise():
    up = np.zeros(5)
    down = np.array([0, -1, -2, 5, -3], dtype=float)
    osc = np.full(5, 40.0)
    at = alphatrend_from_bands(up, down, osc)
    assert list(at) == [0, -1, -2, -2, -3]


def test_crossover_uses_the_two_bar_lag():
    buy = np.array([1, 1, 1, 1, 2], dtype=float)
    sell = np.array([5, 5, 5, 5, 4], dtype=float)
    quiet = np.array([1, 2, 3, 4, 5], dtype=float)
    assert crossover_signals(buy, warmup=0)[-1] == 1
    assert crossover_signals(sell, warmup=0)[-1] == -1
    assert crossover_signals(quiet, warmup=0)[-1] == 0
    assert crossover_signals(buy, warmup=10)[-1] == 0
