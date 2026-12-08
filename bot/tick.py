"""One catch-up pass for the cloud paper bot.

GitHub Actions runs this every five minutes. It reads the last processed
candle from site/data/state.json, walks every closed candle since then, and
writes the paper book back as JSON. The first run only marks the latest
candle so it does not invent a history of trades.

Prices are Binance spot candles from data-api.binance.vision. That host
answers from US runners. fapi.binance.com often returns HTTP 451 there.
These are spot prices, not the SOLUSDT perpetual.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
import pandas as pd

from bot.config import load_settings
from bot.fills import Position
from bot.fx import fetch_gbp_rate
from bot.paths import SITE_DATA
from bot.simulate import Book, prepare, step_bar
from bot.sizing import SymbolFilters

SOURCE = "Binance spot via data-api.binance.vision (not the futures price)"
KLINES = "https://data-api.binance.vision/api/v3/klines"


def bot_is_enabled(cfg) -> bool:
    raw = os.environ.get("BOT_ENABLED", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return bool(cfg.bot_enabled)


def fetch_spot_klines(symbol: str, interval: str, limit: int = 1000) -> list[dict]:
    response = httpx.get(
        KLINES,
        params={"symbol": symbol, "interval": interval, "limit": limit},
        timeout=20.0,
        headers={"User-Agent": "sol-desk"},
    )
    response.raise_for_status()
    now = int(time.time() * 1000)
    rows = []
    for item in response.json():
        close_time = int(item[6])
        if close_time >= now:
            continue
        rows.append(
            {
                "open_time": int(item[0]),
                "open": float(item[1]),
                "high": float(item[2]),
                "low": float(item[3]),
                "close": float(item[4]),
                "volume": float(item[5]),
                "close_time": close_time,
            }
        )
    rows.sort(key=lambda row: row["open_time"])
    return rows


def catch_up(rows: list[dict], book: Book, last_open: int, cfg, usd_per_gbp: float, filters: SymbolFilters) -> tuple[int, list[dict]]:
    """Process closed candles after last_open, in order. A last_open of 0 only arms the clock."""
    if not rows:
        return last_open, []
    if not last_open:
        return int(rows[-1]["open_time"]), []
    frame = pd.DataFrame(rows)
    featured = prepare(frame, cfg)
    closed: list[dict] = []
    newest = last_open
    for _, series in featured.iterrows():
        row = {}
        for key, value in series.items():
            if value is None or (isinstance(value, float) and value != value):
                row[key] = None
            elif hasattr(value, "item") and not isinstance(value, str):
                try:
                    row[key] = value.item()
                except (ValueError, AttributeError):
                    row[key] = value
            else:
                row[key] = value
        row["open_time"] = int(row["open_time"])
        row["close_time"] = int(row["close_time"])
        row["signal"] = int(row.get("signal") or 0)
        if row["open_time"] <= last_open:
            continue
        closed.extend(step_bar(book, row, cfg, usd_per_gbp, filters, entries_enabled=True))
        newest = row["open_time"]
    return newest, closed


def _position_dict(pos: Position | None) -> dict | None:
    if pos is None:
        return None
    return {
        "side": pos.side,
        "qty": pos.qty,
        "entry_price": pos.entry_price,
        "entry_time": pos.entry_time,
        "entry_candle_open": pos.entry_candle_open,
        "sl": pos.sl,
        "tp": pos.tp,
        "liq": pos.liq,
        "margin_usdt": pos.margin_usdt,
        "entry_fee": pos.entry_fee,
        "entry_slippage": pos.entry_slippage,
        "leverage": pos.leverage,
        "atr": pos.atr,
    }


def _position_from(data: dict | None) -> Position | None:
    if not data:
        return None
    return Position(
        side=data["side"],
        qty=float(data["qty"]),
        entry_price=float(data["entry_price"]),
        entry_time=int(data["entry_time"]),
        entry_candle_open=int(data["entry_candle_open"]),
        sl=float(data["sl"]),
        tp=float(data.get("tp") or 0),
        liq=float(data.get("liq") or 0),
        margin_usdt=float(data["margin_usdt"]),
        entry_fee=float(data.get("entry_fee") or 0),
        entry_slippage=float(data.get("entry_slippage") or 0),
        leverage=int(data.get("leverage") or 10),
        atr=float(data.get("atr") or 0),
    )


def load_book(state: dict, starting_usdt: float) -> Book:
    book = Book(
        wallet_usdt=float(state.get("wallet_usdt") or starting_usdt),
        position=_position_from(state.get("position")),
        cooldown_until_ms=int(state.get("cooldown_until_ms") or 0),
        daily_realised=dict(state.get("daily_realised") or {}),
        last_event=str(state.get("last_event") or "Waiting for the first tick"),
    )
    return book


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def notify(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True},
            timeout=15.0,
        )
    except httpx.HTTPError:
        pass


def run(data_dir: Path | None = None) -> dict:
    cfg = load_settings()
    folder = data_dir or SITE_DATA
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "state.json"
    trades_path = folder / "trades.json"
    equity_path = folder / "equity.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    trades = json.loads(trades_path.read_text(encoding="utf-8")) if trades_path.exists() else []
    equity = json.loads(equity_path.read_text(encoding="utf-8")) if equity_path.exists() else []
    quote = fetch_gbp_rate(cfg.fallback_usd_per_gbp)
    enabled = bot_is_enabled(cfg)
    now = int(time.time() * 1000)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    base = {
        "symbol": cfg.symbol,
        "timeframe": cfg.timeframe,
        "price_source": SOURCE,
        "strategy_label": "Trend Surge (reimplementation of GapAlgo's published logic)",
        "last_tick_ms": now,
        "bot_enabled": enabled,
        "usd_per_gbp": quote.usd_per_gbp,
        "fx_source": quote.source,
        "entry_mode": cfg.entry_mode,
        "actions_url": f"https://github.com/{repo}/actions/workflows/tick.yml" if repo else "",
        "settings_hint": "Pause with the BOT_ENABLED repository variable, or set bot_enabled: false in config.yaml.",
    }
    if not enabled:
        state.update(base)
        state["last_event"] = "Paused. BOT_ENABLED is off, so this tick did not move the book."
        write_json(state_path, state)
        return state
    rows = fetch_spot_klines(cfg.symbol, cfg.timeframe, 1000)
    book = load_book(state, cfg.starting_balance_gbp * quote.usd_per_gbp)
    last_open = int(state.get("last_processed_open_time") or 0)
    newest, closed = catch_up(rows, book, last_open, cfg, quote.usd_per_gbp, SymbolFilters())
    if not last_open and not closed:
        book.last_event = "Armed on the latest closed candle. The next one can open a paper long."
    for trade in closed:
        trades.append(trade)
        notify(
            f"SOL Desk cloud — {trade['side']} closed ({trade['exit_reason']})\n"
            f"Net {trade['net_pnl_usdt']:.2f} USDT (£{trade['net_pnl_gbp']:.2f})\n"
            f"Fees {trade['fees_usdt']:.2f} USDT"
        )
    if book.position is not None and not any(item.get("status") == "open" for item in trades):
        opened = _position_dict(book.position)
        opened["status"] = "open"
        opened["fee_note"] = "simulated taker"
        trades.append(opened)
        notify(
            f"SOL Desk cloud — long opened\n"
            f"Fill {book.position.entry_price:.4f}\n"
            f"Size {book.position.qty:.2f} SOL\n"
            f"Stop {book.position.sl:.4f}"
        )
    trades = [item for item in trades if item.get("status") != "open"]
    if book.position is not None:
        current = _position_dict(book.position)
        current["status"] = "open"
        trades.append(current)
    mark = 0.0
    price = rows[-1]["close"] if rows else None
    if book.position is not None and price:
        mark = (price - book.position.entry_price) * book.position.qty
    equity.append(
        {
            "ts": now,
            "equity_usdt": book.wallet_usdt + mark,
            "equity_gbp": (book.wallet_usdt + mark) / quote.usd_per_gbp,
        }
    )
    equity = equity[-5000:]
    trades = trades[-400:]
    featured_note = book.last_event
    state = {
        **base,
        "last_processed_open_time": newest,
        "wallet_usdt": book.wallet_usdt,
        "cooldown_until_ms": book.cooldown_until_ms,
        "daily_realised": book.daily_realised,
        "position": _position_dict(book.position),
        "last_event": featured_note,
        "last_price": price,
    }
    write_json(state_path, state)
    write_json(trades_path, trades)
    write_json(equity_path, equity)
    return state


def main() -> None:
    state = run()
    print(
        f"tick {state.get('timeframe')} enabled={state.get('bot_enabled')} "
        f"price={state.get('last_price')} event={state.get('last_event')}"
    )


if __name__ == "__main__":
    main()
