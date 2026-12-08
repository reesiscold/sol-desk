from bot.sizing import (
    SOLUSDT_FILTERS,
    SymbolFilters,
    floor_to_step,
    liquidation_price,
    margin_usdt,
    notional_usdt,
    position_quantity,
    protective_prices,
)


def test_margin_and_notional_for_the_default_desk():
    assert margin_usdt(1500, 1.27) == 1905
    assert notional_usdt(1500, 1.27, 10) == 19050


def test_quantity_respects_step_and_minimum():
    filters = SymbolFilters(step_size=0.01, min_qty=0.01, max_qty=6000, tick_size=0.01, min_notional=5)
    qty, _ = position_quantity(
        margin_gbp=1500, usd_per_gbp=1.27, leverage=10, price=100, filters=filters
    )
    assert qty == 190.5
    whole = SymbolFilters(step_size=1, min_qty=1, max_qty=6000, tick_size=0.01, min_notional=5)
    qty, _ = position_quantity(
        margin_gbp=1500, usd_per_gbp=1.27, leverage=10, price=100, filters=whole
    )
    assert qty == 190
    tiny, note = position_quantity(
        margin_gbp=1, usd_per_gbp=1, leverage=1, price=100000, filters=SymbolFilters(min_qty=1, step_size=1)
    )
    assert tiny == 0
    assert "minimum" in note


def test_floor_does_not_round_up():
    assert floor_to_step(1.239, 0.01) == 1.23


def test_stop_and_target_sit_on_the_right_side():
    sl, tp = protective_prices(
        side="long",
        entry=100,
        atr_value=2,
        tick=0.01,
        stop_mode="atr",
        target_mode="atr",
        stop_atr_mult=1.8,
        target_atr_mult=3.2,
        stop_percent=0.8,
        target_percent=1.6,
    )
    assert sl == 96.4
    assert tp == 106.4
    sl, tp = protective_prices(
        side="short",
        entry=100,
        atr_value=2,
        tick=0.01,
        stop_mode="atr",
        target_mode="atr",
        stop_atr_mult=1.8,
        target_atr_mult=3.2,
        stop_percent=0.8,
        target_percent=1.6,
    )
    assert sl == 103.6
    assert tp == 93.6


def test_percent_stop_and_liquidation_model():
    sl, tp = protective_prices(
        side="long",
        entry=100,
        atr_value=None,
        tick=0.01,
        stop_mode="percent",
        target_mode="percent",
        stop_atr_mult=1,
        target_atr_mult=1,
        stop_percent=0.8,
        target_percent=1.6,
    )
    assert sl == 99.2
    assert tp == 101.6
    assert liquidation_price("long", 100, 10, 0.005) == 90.5
    assert round(liquidation_price("short", 100, 10, 0.005), 4) == 109.5
    assert SOLUSDT_FILTERS.step_size == 0.01
