from bot.config import Settings
from bot.fills import Position, protective_exit
from bot.simulate import Book, run_simulation, step_bar
from bot.sizing import SymbolFilters

import pandas as pd
import pytest


def _cfg(**overrides) -> Settings:
    cfg = Settings(
        slippage_bps=0,
        taker_fee_rate=0.001,
        margin_per_trade_gbp=1000,
        starting_balance_gbp=10000,
        leverage=1,
        cooldown_candles=3,
        stop_mode="atr",
        target_mode="atr",
        stop_atr_mult=1.5,
        target_atr_mult=2.0,
        daily_max_loss_gbp=0,
        allow_shorts=False,
        entry_mode="crossover",
        ema_filter=False,
        volume_filter=False,
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _row(i, **overrides):
    start = 1_700_000_000_000
    row = {
        "open_time": start + i * 300_000,
        "close_time": start + (i + 1) * 300_000 - 1,
        "open": 100.0,
        "high": 100.0,
        "low": 100.0,
        "close": 100.0,
        "volume": 1000.0,
        "signal": 0,
        "stop_atr": 2.0,
        "ema": 90.0,
        "vol_sma": 100.0,
    }
    row.update(overrides)
    return row


FILTERS = SymbolFilters()


def test_take_profit_books_fees_and_net():
    book = Book(wallet_usdt=10000)
    cfg = _cfg()
    step_bar(book, _row(0, signal=1), cfg, 1.0, FILTERS)
    assert book.position is not None
    assert book.position.qty == 10
    assert book.position.sl == 97
    assert book.position.tp == 104
    closed = step_bar(book, _row(1, high=105, low=99), cfg, 1.0, FILTERS)
    assert len(closed) == 1
    trade = closed[0]
    assert trade["exit_reason"] == "TAKE_PROFIT"
    assert trade["gross_pnl_usdt"] == pytest.approx(40)
    assert trade["fees_usdt"] == pytest.approx(2.04)
    assert trade["net_pnl_usdt"] == pytest.approx(37.96)
    assert trade["net_pnl_gbp"] == pytest.approx(trade["net_pnl_usdt"])


def test_both_sides_of_the_candle_take_the_stop():
    book = Book(wallet_usdt=10000)
    cfg = _cfg()
    step_bar(book, _row(0, signal=1), cfg, 1.0, FILTERS)
    closed = step_bar(book, _row(1, high=110, low=90), cfg, 1.0, FILTERS)
    assert closed[0]["exit_reason"] == "STOP"
    assert closed[0]["exit_price"] == 97
    assert closed[0]["gross_pnl_usdt"] == -30


def test_cooldown_blocks_the_next_entry():
    book = Book(wallet_usdt=10000)
    cfg = _cfg(cooldown_candles=3)
    step_bar(book, _row(0, signal=1), cfg, 1.0, FILTERS)
    step_bar(book, _row(1, high=110, low=90), cfg, 1.0, FILTERS)
    step_bar(book, _row(2, signal=1), cfg, 1.0, FILTERS)
    assert book.position is None
    assert "cooldown" in book.last_event
    step_bar(book, _row(4, signal=1), cfg, 1.0, FILTERS)
    assert book.position is not None


def test_flat_sell_does_not_open_a_short():
    book = Book(wallet_usdt=10000)
    step_bar(book, _row(0, signal=-1), _cfg(), 1.0, FILTERS)
    assert book.position is None
    assert "short" in book.last_event


def test_signal_closes_a_long():
    book = Book(wallet_usdt=10000)
    cfg = _cfg(cooldown_candles=0)
    step_bar(book, _row(0, signal=1), cfg, 1.0, FILTERS)
    closed = step_bar(book, _row(1, signal=-1, close=101), cfg, 1.0, FILTERS)
    assert closed[0]["exit_reason"] == "SIGNAL"
    assert closed[0]["exit_price"] == 101
    assert book.position is None


def test_ema_and_volume_filters_block_entries():
    book = Book(wallet_usdt=10000)
    cfg = _cfg(ema_filter=True)
    step_bar(book, _row(0, signal=1, close=100, ema=110), cfg, 1.0, FILTERS)
    assert book.position is None
    cfg = _cfg(volume_filter=True, volume_multiplier=1.2)
    step_bar(book, _row(1, signal=1, volume=10, vol_sma=100), cfg, 1.0, FILTERS)
    assert book.position is None
    step_bar(book, _row(2, signal=1, volume=200, vol_sma=100), cfg, 1.0, FILTERS)
    assert book.position is not None


def test_kill_switch_flattens_and_blocks():
    book = Book(wallet_usdt=10000)
    cfg = _cfg(daily_max_loss_gbp=1, stop_mode="percent", stop_percent=20, target_mode="percent", target_percent=20)
    step_bar(book, _row(0, signal=1), cfg, 1.0, FILTERS)
    closed = step_bar(book, _row(1, open=100, high=100, low=90, close=90), cfg, 1.0, FILTERS)
    assert closed[0]["exit_reason"] == "KILL_SWITCH"
    step_bar(book, _row(2, signal=1), cfg, 1.0, FILTERS)
    assert book.position is None
    assert "daily loss" in book.last_event


def test_gap_and_liquidation_paths():
    long = Position(
        side="long", qty=1, entry_price=100, entry_time=0, entry_candle_open=0,
        sl=97, tp=110, liq=90.5, margin_usdt=10, entry_fee=0, entry_slippage=0,
        leverage=10, atr=1,
    )
    gap = protective_exit(long, 96, 97, 95, _cfg())
    assert gap.reason == "STOP" and gap.ref_price == 96
    through = protective_exit(long, 90, 91, 89, _cfg())
    assert through.reason == "LIQUIDATION"
    wide = Position(
        side="long", qty=1, entry_price=100, entry_time=0, entry_candle_open=0,
        sl=80, tp=120, liq=90.5, margin_usdt=10, entry_fee=0, entry_slippage=0,
        leverage=10, atr=1,
    )
    liq = protective_exit(wide, 100, 101, 80, _cfg())
    assert liq.reason == "LIQUIDATION"


def test_backtest_loop_runs_on_a_synthetic_frame():
    rows = []
    price = 100.0
    for i in range(80):
        price += 0.4 if i % 12 < 7 else -0.25
        rows.append(
            {
                "open_time": 1_700_000_000_000 + i * 300_000,
                "close_time": 1_700_000_000_000 + (i + 1) * 300_000 - 1,
                "open": price - 0.2,
                "high": price + 0.5,
                "low": price - 0.5,
                "close": price,
                "volume": 1000 + i,
            }
        )
    result = run_simulation(pd.DataFrame(rows), _cfg(cooldown_candles=1), 1.27)
    assert result.usd_per_gbp == 1.27
    assert result.max_drawdown_usdt >= 0
    assert result.fees_usdt >= 0
