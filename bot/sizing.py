"""Position size and stop/target prices.

Margin is a GBP amount converted to USDT at the desk's GBP rate.
Notional = margin_usdt * leverage. Quantity = notional / fill price,
floored to the exchange step size.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP


@dataclass(frozen=True)
class SymbolFilters:
    step_size: float = 0.01
    min_qty: float = 0.01
    max_qty: float = 6000.0
    tick_size: float = 0.01
    min_notional: float = 5.0


# Matches SOLUSDT USD-M filters read from the futures exchangeInfo endpoint.
SOLUSDT_FILTERS = SymbolFilters()


def _dec(value: float | str) -> Decimal:
    return Decimal(str(value))


def floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        return float(value)
    q = (_dec(value) / _dec(step)).to_integral_value(rounding=ROUND_DOWN)
    return float(q * _dec(step))


def round_to_tick(value: float, tick: float) -> float:
    if tick <= 0:
        return float(value)
    units = (_dec(value) / _dec(tick)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return float(units * _dec(tick))


def format_step(value: float, step: float) -> str:
    """String quantity/price that does not carry binary float junk."""
    if step <= 0:
        return format(_dec(value), "f")
    q = (_dec(value) / _dec(step)).to_integral_value(rounding=ROUND_DOWN) * _dec(step)
    return format(q, "f")


def margin_usdt(margin_gbp: float, usd_per_gbp: float) -> float:
    if margin_gbp <= 0 or usd_per_gbp <= 0:
        return 0.0
    return float(margin_gbp) * float(usd_per_gbp)


def notional_usdt(margin_gbp: float, usd_per_gbp: float, leverage: float) -> float:
    return margin_usdt(margin_gbp, usd_per_gbp) * float(leverage)


def position_quantity(
    *,
    margin_gbp: float,
    usd_per_gbp: float,
    leverage: float,
    price: float,
    filters: SymbolFilters,
) -> tuple[float, str]:
    """Return (quantity, note). Quantity 0 means the trade cannot be placed."""
    if price <= 0 or leverage <= 0:
        return 0.0, "price or leverage is not usable"
    raw = notional_usdt(margin_gbp, usd_per_gbp, leverage) / price
    note = ""
    if filters.max_qty and raw > filters.max_qty:
        raw = filters.max_qty
        note = "quantity capped at the exchange maximum, so margin is under the configured amount"
    qty = floor_to_step(raw, filters.step_size)
    if qty < filters.min_qty:
        return 0.0, "quantity is below the exchange minimum"
    if filters.min_notional and qty * price < filters.min_notional:
        return 0.0, "notional is below the exchange minimum"
    return qty, note


def protective_prices(
    *,
    side: str,
    entry: float,
    atr_value: float,
    tick: float,
    stop_mode: str,
    target_mode: str,
    stop_atr_mult: float,
    target_atr_mult: float,
    stop_percent: float,
    target_percent: float,
) -> tuple[float, float] | None:
    """Stop and target on the correct side of the fill. None if they cannot be built."""
    if entry <= 0:
        return None
    if stop_mode == "atr":
        if atr_value is None or not (atr_value > 0) or stop_atr_mult <= 0:
            return None
        stop_dist = atr_value * stop_atr_mult
    else:
        if stop_percent <= 0:
            return None
        stop_dist = entry * stop_percent / 100.0
    if target_mode == "off":
        target_dist = None
    elif target_mode == "atr":
        if atr_value is None or not (atr_value > 0) or target_atr_mult <= 0:
            return None
        target_dist = atr_value * target_atr_mult
    else:
        if target_percent <= 0:
            return None
        target_dist = entry * target_percent / 100.0
    tick = tick if tick > 0 else 0.01
    if side == "long":
        sl = round_to_tick(entry - stop_dist, tick)
        tp = 0.0 if target_dist is None else round_to_tick(entry + target_dist, tick)
        if sl >= entry:
            sl = round_to_tick(entry - tick, tick)
        if target_dist is not None and tp <= entry:
            tp = round_to_tick(entry + tick, tick)
    elif side == "short":
        sl = round_to_tick(entry + stop_dist, tick)
        tp = 0.0 if target_dist is None else round_to_tick(entry - target_dist, tick)
        if sl <= entry:
            sl = round_to_tick(entry + tick, tick)
        if target_dist is not None and tp >= entry:
            tp = round_to_tick(entry - tick, tick)
    else:
        return None
    if sl <= 0 or (target_dist is not None and tp <= 0):
        return None
    return float(sl), float(tp)


def liquidation_price(side: str, entry: float, leverage: float, maintenance_margin_rate: float) -> float:
    """Approximate isolated liquidation price for a position that uses the whole margin.

    This is a teaching model, not the exchange's full formula. In testnet mode the
    dashboard prefers the liquidation price the exchange reports.
    """
    if entry <= 0 or leverage <= 0:
        return 0.0
    mmr = max(0.0, float(maintenance_margin_rate))
    if side == "long":
        price = entry * (1.0 - (1.0 / leverage) + mmr)
    else:
        price = entry * (1.0 + (1.0 / leverage) - mmr)
    return max(0.0, float(price))
