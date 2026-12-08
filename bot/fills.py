"""Fees, slippage, and stop / target / liquidation fills shared by sim and backtest."""

from __future__ import annotations

from dataclasses import dataclass

from bot.config import Settings


@dataclass
class Position:
    side: str
    qty: float
    entry_price: float
    entry_time: int
    entry_candle_open: int
    sl: float
    tp: float
    liq: float
    margin_usdt: float
    entry_fee: float
    entry_slippage: float
    leverage: int
    atr: float


@dataclass
class ExitPlan:
    reason: str
    ref_price: float
    apply_slippage: bool


def slippage_rate(cfg: Settings) -> float:
    return float(cfg.slippage_bps) / 10_000.0


def apply_slippage(side: str, is_entry: bool, price: float, rate: float) -> float:
    """Move the fill against the trader."""
    if rate <= 0 or price <= 0:
        return float(price)
    if side == "long":
        return price * (1.0 + rate) if is_entry else price * (1.0 - rate)
    return price * (1.0 - rate) if is_entry else price * (1.0 + rate)


def fee_usdt(price: float, qty: float, rate: float) -> float:
    return abs(price * qty * rate)


def gross_pnl(side: str, entry: float, exit_price: float, qty: float) -> float:
    if side == "long":
        return (exit_price - entry) * qty
    return (entry - exit_price) * qty


def unrealised(pos: Position, price: float) -> float:
    return gross_pnl(pos.side, pos.entry_price, price, pos.qty)


def protective_exit(pos: Position, open_: float, high: float, low: float, cfg: Settings) -> ExitPlan | None:
    """Intrabar stop, target, or liquidation.

    If price trades through both the stop and the target, the stop is taken.
    A gap through the stop fills at the open (then slippage), not at the stop.
    A gap through liquidation, or a stop that sits beyond liquidation, books a
    liquidation at the liquidation price. Loss is later capped at the margin.
    """
    if pos.side == "long":
        return _exit_long(pos, open_, high, low)
    return _exit_short(pos, open_, high, low)


def _exit_long(pos: Position, open_: float, high: float, low: float) -> ExitPlan | None:
    hit_sl = low <= pos.sl
    hit_tp = pos.tp > 0 and high >= pos.tp
    hit_liq = low <= pos.liq if pos.liq > 0 else False
    sl_beyond_liq = pos.liq > 0 and pos.sl <= pos.liq
    if open_ <= pos.liq and pos.liq > 0:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if hit_liq and sl_beyond_liq:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if (hit_sl or (hit_liq and sl_beyond_liq)) and hit_tp:
        if hit_liq and sl_beyond_liq:
            return ExitPlan("LIQUIDATION", pos.liq, False)
        return _stop_long(pos, open_)
    if hit_liq and not hit_sl:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if hit_sl:
        return _stop_long(pos, open_)
    if hit_tp:
        raw = open_ if open_ > pos.tp else pos.tp
        return ExitPlan("TAKE_PROFIT", raw, True)
    return None


def _stop_long(pos: Position, open_: float) -> ExitPlan:
    if pos.liq > 0 and open_ <= pos.liq:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if open_ < pos.sl:
        return ExitPlan("STOP", open_, True)
    return ExitPlan("STOP", pos.sl, True)


def _exit_short(pos: Position, open_: float, high: float, low: float) -> ExitPlan | None:
    hit_sl = high >= pos.sl
    hit_tp = pos.tp > 0 and low <= pos.tp
    hit_liq = high >= pos.liq if pos.liq > 0 else False
    sl_beyond_liq = pos.liq > 0 and pos.sl >= pos.liq
    if pos.liq > 0 and open_ >= pos.liq:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if hit_liq and sl_beyond_liq:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if (hit_sl or (hit_liq and sl_beyond_liq)) and hit_tp:
        if hit_liq and sl_beyond_liq:
            return ExitPlan("LIQUIDATION", pos.liq, False)
        return _stop_short(pos, open_)
    if hit_liq and not hit_sl:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if hit_sl:
        return _stop_short(pos, open_)
    if hit_tp:
        raw = open_ if open_ < pos.tp else pos.tp
        return ExitPlan("TAKE_PROFIT", raw, True)
    return None


def _stop_short(pos: Position, open_: float) -> ExitPlan:
    if pos.liq > 0 and open_ >= pos.liq:
        return ExitPlan("LIQUIDATION", pos.liq, False)
    if open_ > pos.sl:
        return ExitPlan("STOP", open_, True)
    return ExitPlan("STOP", pos.sl, True)
