"""One-bar decision and fill logic used by the live simulator and the backtest."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from bot.config import TIMEFRAMES, Settings
from bot.fills import (
    ExitPlan,
    Position,
    apply_slippage,
    fee_usdt,
    gross_pnl,
    protective_exit,
    slippage_rate,
    unrealised,
)
from bot.indicators import add_indicators, atr
from bot.sizing import SymbolFilters, liquidation_price, position_quantity, protective_prices
from bot.trend_surge import ribbon, trend_surge

LONDON = ZoneInfo("Europe/London")


def london_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=LONDON).date().isoformat()


@dataclass
class Book:
    wallet_usdt: float
    position: Position | None = None
    cooldown_until_ms: int = 0
    daily_realised: dict[str, float] = field(default_factory=dict)
    last_event: str = "Waiting for the first closed candle"


@dataclass
class Action:
    kind: str
    reason: str
    ref_price: float
    apply_slippage: bool
    side: str = ""


@dataclass
class Plan:
    actions: list[Action]
    note: str = ""


def prepare(frame: pd.DataFrame, cfg: Settings) -> pd.DataFrame:
    warmup = max(int(cfg.alphatrend_period) * 3, 3)
    if cfg.ema_filter:
        warmup = max(warmup, int(cfg.ema_period))
    out = add_indicators(
        frame,
        period=int(cfg.alphatrend_period),
        coeff=float(cfg.alphatrend_coeff),
        use_rsi=bool(cfg.alphatrend_use_rsi),
        ema_period=int(cfg.ema_period),
        volume_period=int(cfg.volume_sma_period),
        warmup=warmup,
    )
    high = out["high"].to_numpy(dtype=float)
    low = out["low"].to_numpy(dtype=float)
    close = out["close"].to_numpy(dtype=float)
    out["stop_atr"] = atr(high, low, close, int(cfg.atr_period))
    out["at_lag2"] = out["at"].shift(2)
    surge = trend_surge(
        close,
        fast=int(cfg.surge_fast),
        slow=int(cfg.surge_slow),
        slope_bars=int(cfg.surge_slope_bars),
        chop_sensitivity=float(cfg.surge_chop_sensitivity),
        chop_lookback=int(cfg.surge_chop_lookback),
        strength_lookback=int(cfg.surge_strength_lookback),
    )
    out["surge"] = surge["state"]
    out["surge_strength"] = surge["strength"]
    out["surge_fast"] = surge["fast_ema"]
    out["surge_slow"] = surge["slow_ema"]
    for index, series in enumerate(
        ribbon(close, [cfg.ribbon_1, cfg.ribbon_2, cfg.ribbon_3, cfg.ribbon_4, cfg.ribbon_5]),
        start=1,
    ):
        out[f"ribbon_{index}"] = series
    return out


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _signal_exit(side: str, signal: int) -> bool:
    return (side == "long" and signal == -1) or (side == "short" and signal == 1)


def _at_green(row: dict) -> bool:
    if not _finite(row.get("at")) or not _finite(row.get("at_lag2")):
        return False
    return float(row["at"]) > float(row["at_lag2"])


def _entry_side(signal: int, allow_shorts: bool) -> str | None:
    if signal == 1:
        return "long"
    if signal == -1 and allow_shorts:
        return "short"
    return None


def _filters_ok(side: str, row: dict, cfg: Settings) -> tuple[bool, str]:
    if cfg.ema_filter:
        if not _finite(row.get("ema")):
            return False, "EMA is not ready yet"
        ema = float(row["ema"])
        close = float(row["close"])
        if side == "long" and close <= ema:
            return False, "EMA filter: price is not above the average"
        if side == "short" and close >= ema:
            return False, "EMA filter: price is not below the average"
    if cfg.volume_filter:
        if not _finite(row.get("vol_sma")):
            return False, "volume average is not ready yet"
        need = float(row["vol_sma"]) * float(cfg.volume_multiplier)
        if float(row["volume"]) <= need:
            return False, "volume filter: this candle is too quiet"
    return True, ""


def plan_bar(book: Book, row: dict, cfg: Settings, usd_per_gbp: float, *, entries_enabled: bool) -> Plan:
    """Decide what this closed candle should do. Does not change the book."""
    actions: list[Action] = []
    notes: list[str] = []
    pos = book.position
    open_time = int(row["open_time"])
    if pos is not None and open_time > int(pos.entry_candle_open):
        prot = protective_exit(pos, float(row["open"]), float(row["high"]), float(row["low"]), cfg)
        if prot is not None:
            actions.append(Action("exit", prot.reason, prot.ref_price, prot.apply_slippage))
            pos = None
        else:
            limit = float(cfg.daily_max_loss_gbp) * float(usd_per_gbp)
            day = london_day(int(row["close_time"]))
            day_real = float(book.daily_realised.get(day, 0.0))
            mark = unrealised(book.position, float(row["close"]))
            est_fee = fee_usdt(float(row["close"]), book.position.qty, cfg.taker_fee_rate)
            if limit > 0 and day_real + mark - est_fee <= -limit:
                actions.append(Action("exit", "KILL_SWITCH", float(row["close"]), True))
                pos = None
            elif entries_enabled and _signal_exit(book.position.side, int(row.get("signal") or 0)):
                actions.append(Action("exit", "SIGNAL", float(row["close"]), True))
                pos = None
            elif not entries_enabled:
                notes.append("bot is stopped — stop and target stay active")
    if pos is None and entries_enabled:
        if cfg.entry_mode == "crossover":
            signal = int(row.get("signal") or 0)
            side = _entry_side(signal, cfg.allow_shorts)
            if signal == 0:
                notes.append("no cross on this candle")
            elif side is None:
                notes.append("SELL while flat — short entries are off")
            else:
                _maybe_enter(actions, notes, side, row, cfg)
        else:
            at_green = _at_green(row)
            surge = str(row.get("surge") or "chop")
            if at_green and surge == "bullish":
                _maybe_enter(actions, notes, "long", row, cfg)
            elif not at_green and surge != "bullish":
                notes.append("waiting — AlphaTrend and Trend Surge are not both green")
            elif not at_green:
                notes.append("waiting — AlphaTrend is red")
            else:
                notes.append(f"waiting — Trend Surge is {surge}")
    elif pos is not None and not notes and not actions:
        notes.append("holding")
    elif pos is None and not entries_enabled and not actions:
        notes.append("bot is stopped")
    return Plan(actions, " · ".join(notes))


def _maybe_enter(actions: list[Action], notes: list[str], side: str, row: dict, cfg: Settings) -> None:
    ok, why = _filters_ok(side, row, cfg)
    if not ok:
        notes.append(f"{side} skipped — {why}")
    elif cfg.stop_mode == "atr" and not _finite(row.get("stop_atr")):
        notes.append("indicator still warming up")
    elif cfg.max_open_positions < 1:
        notes.append("new entries are switched off (max positions is 0)")
    else:
        actions.append(Action("enter", "SIGNAL", float(row["close"]), True, side))


def can_open(book: Book, row: dict, cfg: Settings, usd_per_gbp: float) -> tuple[bool, str]:
    limit_gbp = float(cfg.daily_max_loss_gbp)
    if limit_gbp > 0:
        day = london_day(int(row["close_time"]))
        lost = float(book.daily_realised.get(day, 0.0))
        if lost <= -limit_gbp * float(usd_per_gbp):
            return False, "daily loss limit"
    open_time = int(row["open_time"])
    if open_time < int(book.cooldown_until_ms):
        tf = TIMEFRAMES[cfg.timeframe]
        left = max(1, math.ceil((book.cooldown_until_ms - open_time) / tf))
        return False, f"cooldown ({left} candle{'s' if left != 1 else ''} left)"
    margin = float(cfg.margin_per_trade_gbp) * float(usd_per_gbp)
    if book.wallet_usdt < margin:
        return False, "paper wallet is below the margin for one trade"
    return True, ""


def _arm_cooldown(book: Book, exit_open_time: int, cfg: Settings) -> None:
    tf = TIMEFRAMES[cfg.timeframe]
    if cfg.cooldown_candles <= 0:
        book.cooldown_until_ms = int(exit_open_time)
    else:
        book.cooldown_until_ms = int(exit_open_time) + int(cfg.cooldown_candles) * tf


def close_position(
    book: Book,
    pos: Position,
    plan: ExitPlan | Action,
    *,
    exit_open_time: int,
    close_time: int,
    cfg: Settings,
    usd_per_gbp: float,
    fee_note: str = "simulated taker",
    exit_fee_override: float | None = None,
) -> dict:
    rate = slippage_rate(cfg)
    if plan.apply_slippage:
        fill = apply_slippage(pos.side, False, plan.ref_price, rate)
    else:
        fill = float(plan.ref_price)
    exit_slip = abs(fill - float(plan.ref_price)) * pos.qty
    gross = gross_pnl(pos.side, pos.entry_price, fill, pos.qty)
    if exit_fee_override is None:
        exit_fee = fee_usdt(fill, pos.qty, cfg.taker_fee_rate)
    else:
        exit_fee = float(exit_fee_override)
    if plan.reason == "LIQUIDATION":
        extra = max(0.0, -gross) + exit_fee
        if extra > pos.margin_usdt:
            exit_fee = min(exit_fee, pos.margin_usdt)
            gross = -(pos.margin_usdt - exit_fee)
            exit_slip = 0.0
    net = gross - pos.entry_fee - exit_fee
    book.wallet_usdt += gross - exit_fee
    day = london_day(int(close_time))
    book.daily_realised[day] = float(book.daily_realised.get(day, 0.0)) + net
    _arm_cooldown(book, exit_open_time, cfg)
    book.position = None
    reason_words = {
        "STOP": "stop-loss",
        "TAKE_PROFIT": "take-profit",
        "SIGNAL": "signal",
        "KILL_SWITCH": "daily loss limit",
        "LIQUIDATION": "liquidation",
        "MANUAL": "manual close",
    }.get(plan.reason, plan.reason)
    book.last_event = f"closed {pos.side} — {reason_words}"
    return {
        "side": pos.side,
        "qty": pos.qty,
        "entry_time": pos.entry_time,
        "exit_time": int(close_time),
        "entry_price": pos.entry_price,
        "exit_price": fill,
        "stop_price": pos.sl,
        "take_profit": pos.tp,
        "liq_price": pos.liq,
        "margin_usdt": pos.margin_usdt,
        "leverage": pos.leverage,
        "gross_pnl_usdt": gross,
        "entry_fee": pos.entry_fee,
        "exit_fee": exit_fee,
        "fees_usdt": pos.entry_fee + exit_fee,
        "slippage_usdt": pos.entry_slippage + exit_slip,
        "net_pnl_usdt": net,
        "net_pnl_gbp": net / usd_per_gbp if usd_per_gbp else 0.0,
        "usd_per_gbp": usd_per_gbp,
        "exit_reason": plan.reason,
        "fee_note": fee_note,
        "entry_candle_open": pos.entry_candle_open,
        "atr": pos.atr,
    }


def try_open(
    book: Book,
    row: dict,
    side: str,
    cfg: Settings,
    usd_per_gbp: float,
    filters: SymbolFilters,
) -> Position | None:
    ok, why = can_open(book, row, cfg, usd_per_gbp)
    if not ok:
        book.last_event = f"{side.upper()} skipped — {why}"
        return None
    rate = slippage_rate(cfg)
    raw = float(row["close"])
    fill = apply_slippage(side, True, raw, rate)
    qty, note = position_quantity(
        margin_gbp=cfg.margin_per_trade_gbp,
        usd_per_gbp=usd_per_gbp,
        leverage=cfg.leverage,
        price=fill,
        filters=filters,
    )
    if qty <= 0:
        book.last_event = f"{side.upper()} skipped — {note or 'quantity rounds to zero'}"
        return None
    atr_value = float(row["stop_atr"]) if _finite(row.get("stop_atr")) else float("nan")
    prices = protective_prices(
        side=side,
        entry=fill,
        atr_value=atr_value,
        tick=filters.tick_size,
        stop_mode=cfg.stop_mode,
        target_mode=cfg.target_mode,
        stop_atr_mult=cfg.stop_atr_mult,
        target_atr_mult=cfg.target_atr_mult,
        stop_percent=cfg.stop_percent,
        target_percent=cfg.target_percent,
    )
    if prices is None:
        book.last_event = f"{side.upper()} skipped — stop and target could not be priced"
        return None
    sl, tp = prices
    entry_fee = fee_usdt(fill, qty, cfg.taker_fee_rate)
    entry_slip = abs(fill - raw) * qty
    margin = float(cfg.margin_per_trade_gbp) * float(usd_per_gbp)
    book.wallet_usdt -= entry_fee
    pos = Position(
        side=side,
        qty=qty,
        entry_price=fill,
        entry_time=int(row["close_time"]),
        entry_candle_open=int(row["open_time"]),
        sl=sl,
        tp=tp,
        liq=liquidation_price(side, fill, cfg.leverage, cfg.maintenance_margin_rate),
        margin_usdt=margin,
        entry_fee=entry_fee,
        entry_slippage=entry_slip,
        leverage=int(cfg.leverage),
        atr=atr_value if _finite(atr_value) else 0.0,
    )
    book.position = pos
    extra = f" ({note})" if note else ""
    book.last_event = f"entered {side}{extra}"
    return pos


def step_bar(
    book: Book,
    row: dict,
    cfg: Settings,
    usd_per_gbp: float,
    filters: SymbolFilters,
    *,
    entries_enabled: bool = True,
) -> list[dict]:
    plan = plan_bar(book, row, cfg, usd_per_gbp, entries_enabled=entries_enabled)
    closed: list[dict] = []
    opened = False
    for action in plan.actions:
        if action.kind == "exit" and book.position is not None:
            closed.append(
                close_position(
                    book,
                    book.position,
                    action,
                    exit_open_time=int(row["open_time"]),
                    close_time=int(row["close_time"]),
                    cfg=cfg,
                    usd_per_gbp=usd_per_gbp,
                )
            )
        elif action.kind == "enter" and book.position is None:
            if try_open(book, row, action.side, cfg, usd_per_gbp, filters) is not None:
                opened = True
    if not closed and not opened:
        book.last_event = plan.note or book.last_event
    return closed


def tick_protect(
    book: Book,
    price: float,
    candle_open: int,
    now_ms: int,
    cfg: Settings,
    usd_per_gbp: float,
) -> dict | None:
    pos = book.position
    if pos is None or int(candle_open) <= int(pos.entry_candle_open):
        return None
    plan = protective_exit(pos, price, price, price, cfg)
    if plan is None:
        return None
    return close_position(
        book,
        pos,
        plan,
        exit_open_time=int(candle_open),
        close_time=int(now_ms),
        cfg=cfg,
        usd_per_gbp=usd_per_gbp,
    )


def manual_close(
    book: Book,
    price: float,
    now_ms: int,
    candle_open: int,
    cfg: Settings,
    usd_per_gbp: float,
    fee_note: str = "simulated taker",
) -> dict | None:
    pos = book.position
    if pos is None:
        return None
    return close_position(
        book,
        pos,
        Action("exit", "MANUAL", price, True),
        exit_open_time=int(candle_open),
        close_time=int(now_ms),
        cfg=cfg,
        usd_per_gbp=usd_per_gbp,
        fee_note=fee_note,
    )


@dataclass
class SimResult:
    trades: list[dict]
    equity: list[dict]
    starting_usdt: float
    ending_usdt: float
    fees_usdt: float
    slippage_usdt: float
    wins: int
    losses: int
    breakeven: int
    net_usdt: float
    max_drawdown_usdt: float
    max_drawdown_pct: float
    profit_factor: float | None
    usd_per_gbp: float


def run_simulation(
    frame: pd.DataFrame,
    cfg: Settings,
    usd_per_gbp: float,
    filters: SymbolFilters | None = None,
) -> SimResult:
    filters = filters or SymbolFilters()
    featured = prepare(frame, cfg)
    starting = float(cfg.starting_balance_gbp) * float(usd_per_gbp)
    book = Book(wallet_usdt=starting)
    trades: list[dict] = []
    equity: list[dict] = []
    for _, series in featured.iterrows():
        row = _row_dict(series)
        trades.extend(step_bar(book, row, cfg, usd_per_gbp, filters, entries_enabled=True))
        mark = 0.0
        est_fee = 0.0
        if book.position is not None:
            mark = unrealised(book.position, float(row["close"]))
            est_fee = fee_usdt(float(row["close"]), book.position.qty, cfg.taker_fee_rate)
        equity_usdt = book.wallet_usdt + mark - est_fee
        equity.append(
            {
                "ts": int(row["close_time"]),
                "equity_usdt": equity_usdt,
                "equity_gbp": equity_usdt / usd_per_gbp if usd_per_gbp else 0.0,
            }
        )
    wins = sum(1 for t in trades if t["net_pnl_usdt"] > 0)
    losses = sum(1 for t in trades if t["net_pnl_usdt"] < 0)
    breakeven = sum(1 for t in trades if t["net_pnl_usdt"] == 0)
    gross_win = sum(t["net_pnl_usdt"] for t in trades if t["net_pnl_usdt"] > 0)
    gross_loss = -sum(t["net_pnl_usdt"] for t in trades if t["net_pnl_usdt"] < 0)
    if gross_loss > 0:
        factor: float | None = gross_win / gross_loss
    elif gross_win > 0:
        factor = None
    else:
        factor = None
    peak = starting
    max_dd = 0.0
    max_dd_pct = 0.0
    for point in equity:
        eq = point["equity_usdt"]
        peak = max(peak, eq)
        dd = peak - eq
        max_dd = max(max_dd, dd)
        if peak > 0:
            max_dd_pct = max(max_dd_pct, dd / peak)
    ending = equity[-1]["equity_usdt"] if equity else starting
    return SimResult(
        trades=trades,
        equity=equity,
        starting_usdt=starting,
        ending_usdt=ending,
        fees_usdt=sum(t["fees_usdt"] for t in trades),
        slippage_usdt=sum(t["slippage_usdt"] for t in trades),
        wins=wins,
        losses=losses,
        breakeven=breakeven,
        net_usdt=sum(t["net_pnl_usdt"] for t in trades),
        max_drawdown_usdt=max_dd,
        max_drawdown_pct=max_dd_pct,
        profit_factor=factor,
        usd_per_gbp=usd_per_gbp,
    )


def _row_dict(series) -> dict:
    row = {}
    for key, value in series.items():
        if value is None or (isinstance(value, float) and math.isnan(value)):
            row[key] = None
        elif hasattr(value, "item"):
            row[key] = value.item()
        else:
            row[key] = value
    return row
