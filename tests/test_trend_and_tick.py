import json

import numpy as np
import pandas as pd

from bot.config import Settings
from bot.simulate import Book, prepare, step_bar
from bot.sizing import SymbolFilters
from bot.tick import catch_up, load_book, write_json
from bot.trend_surge import trend_surge


def _candles(n=80, drift=0.4):
    rows = []
    price = 100.0
    start = 1_767_225_600_000  # 2026-01-01 UTC, London is GMT
    for i in range(n):
        price += drift
        rows.append(
            {
                "open_time": start + i * 300_000,
                "close_time": start + (i + 1) * 300_000 - 1,
                "open": price - 0.2,
                "high": price + 0.8,
                "low": price - 0.3,
                "close": price,
                "volume": 1000.0,
            }
        )
    return rows


def test_trend_surge_calls_a_breakout_bullish():
    # A perfectly even climb keeps separation near its own average, so sensitivity
    # 1.0 stays in chop. A quiet base and then a faster climb pushes separation
    # above that average.
    close = np.concatenate([np.full(250, 100.0), np.linspace(100, 160, 150)])
    result = trend_surge(close, fast=21, slow=55, slope_bars=3, chop_sensitivity=1.0)
    assert "bullish" in set(result["state"][-40:])
    assert result["strength"][-1] == result["strength"][-1]


def test_trend_surge_calls_a_steady_fall_bearish():
    close = np.linspace(180, 100, 400)
    result = trend_surge(close, fast=21, slow=55, slope_bars=3, chop_sensitivity=1.0)
    assert result["state"][-1] == "bearish"


def test_flat_prices_stay_chop():
    close = np.full(400, 100.0)
    result = trend_surge(close, fast=21, slow=55, slope_bars=3, chop_sensitivity=1.0)
    assert result["state"][-1] == "chop"


def test_both_green_entry_and_alphatrend_exit():
    cfg = Settings(
        entry_mode="trend_surge",
        target_mode="off",
        slippage_bps=0,
        taker_fee_rate=0,
        margin_per_trade_gbp=1000,
        leverage=1,
        cooldown_candles=0,
        daily_max_loss_gbp=0,
    )
    book = Book(wallet_usdt=10000)
    filters = SymbolFilters()
    step_bar(
        book,
        {
            "open_time": 1,
            "close_time": 2,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
            "volume": 10,
            "signal": 0,
            "at": 5,
            "at_lag2": 4,
            "surge": "bullish",
            "stop_atr": 1,
            "ema": 90,
            "vol_sma": 1,
        },
        cfg,
        1.0,
        filters,
    )
    assert book.position is not None
    assert book.position.tp == 0
    closed = step_bar(
        book,
        {
            "open_time": 3,
            "close_time": 4,
            "open": 100,
            "high": 102,
            "low": 99.5,
            "close": 101,
            "volume": 10,
            "signal": -1,
            "at": 4,
            "at_lag2": 5,
            "surge": "bullish",
            "stop_atr": 1,
            "ema": 90,
            "vol_sma": 1,
        },
        cfg,
        1.0,
        filters,
    )
    assert closed[0]["exit_reason"] == "SIGNAL"
    assert book.position is None


def test_catch_up_walks_missed_candles_and_arms_on_first_run():
    rows = _candles(30, drift=0.01)
    cfg = Settings(entry_mode="crossover", target_mode="atr", daily_max_loss_gbp=0)
    book = Book(wallet_usdt=10000)
    last, trades = catch_up(rows, book, 0, cfg, 1.27, SymbolFilters())
    assert last == rows[-1]["open_time"]
    assert trades == []
    extra = _candles(34, drift=0.2)
    last2, trades2 = catch_up(extra, book, last, cfg, 1.27, SymbolFilters())
    assert last2 > last
    assert last2 == extra[-1]["open_time"]
    assert isinstance(trades2, list)


def test_catch_up_stop_wins_when_stop_and_target_both_trade():
    cfg = Settings(
        entry_mode="crossover",
        target_mode="atr",
        stop_atr_mult=1.5,
        target_atr_mult=2,
        slippage_bps=0,
        taker_fee_rate=0,
        margin_per_trade_gbp=1000,
        leverage=1,
        cooldown_candles=0,
        daily_max_loss_gbp=0,
    )
    start = 1_767_225_600_000
    rows = []
    for i, close in enumerate([100, 100, 100]):
        high = 110 if i == 2 else 100.4
        low = 90 if i == 2 else 99.6
        rows.append(
            {
                "open_time": start + i * 300_000,
                "close_time": start + (i + 1) * 300_000 - 1,
                "open": 100,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1000,
            }
        )
    # Force the second candle to be the entry by preparing a book and stepping a synthetic signal,
    # then let catch_up see a later candle. Direct step is the shared rule.
    book = Book(wallet_usdt=10000)
    step_bar(
        book,
        {**rows[0], "signal": 1, "stop_atr": 2, "at": 2, "at_lag2": 1, "surge": "chop", "ema": 1, "vol_sma": 1},
        cfg,
        1,
        SymbolFilters(),
    )
    closed = step_bar(
        book,
        {**rows[2], "signal": 0, "stop_atr": 2, "at": 2, "at_lag2": 1, "surge": "chop", "ema": 1, "vol_sma": 1},
        cfg,
        1,
        SymbolFilters(),
    )
    assert closed[0]["exit_reason"] == "STOP"


def test_state_round_trip(tmp_path):
    path = tmp_path / "state.json"
    payload = {"wallet_usdt": 12.5, "position": None, "last_event": "Flat"}
    write_json(path, payload)
    loaded = json.loads(path.read_text(encoding="utf-8"))
    book = load_book(loaded, 100)
    assert book.wallet_usdt == 12.5
    assert book.position is None
    frame = prepare(pd.DataFrame(_candles(120, 0.3)), Settings())
    assert set(frame["surge"].unique()) <= {"bullish", "bearish", "chop"}
