"""SQLite memory for trades, equity, and the paper wallet."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from bot.fills import Position


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv (
                    mode TEXT NOT NULL,
                    k TEXT NOT NULL,
                    v TEXT NOT NULL,
                    PRIMARY KEY (mode, k)
                );
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    entry_time INTEGER NOT NULL,
                    exit_time INTEGER,
                    entry_price REAL NOT NULL,
                    exit_price REAL,
                    stop_price REAL,
                    take_profit REAL,
                    liq_price REAL,
                    margin_usdt REAL,
                    leverage INTEGER,
                    gross_pnl_usdt REAL,
                    entry_fee REAL,
                    exit_fee REAL,
                    fees_usdt REAL,
                    slippage_usdt REAL,
                    net_pnl_usdt REAL,
                    net_pnl_gbp REAL,
                    usd_per_gbp REAL,
                    exit_reason TEXT,
                    status TEXT NOT NULL,
                    fee_note TEXT,
                    entry_candle_open INTEGER,
                    atr REAL
                );
                CREATE TABLE IF NOT EXISTS equity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    equity_usdt REAL NOT NULL,
                    equity_gbp REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_kv(self, mode: str, key: str, default=None):
        with self._lock:
            row = self._conn.execute(
                "SELECT v FROM kv WHERE mode=? AND k=?", (mode, key)
            ).fetchone()
        if row is None:
            return default
        return json.loads(row["v"])

    def set_kv(self, mode: str, key: str, value) -> None:
        payload = json.dumps(value)
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(mode, k, v) VALUES(?,?,?) "
                "ON CONFLICT(mode, k) DO UPDATE SET v=excluded.v",
                (mode, key, payload),
            )
            self._conn.commit()

    def insert_open_trade(self, mode: str, symbol: str, pos: Position, usd_per_gbp: float, fee_note: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO trades (
                    mode, symbol, side, qty, entry_time, entry_price, stop_price, take_profit,
                    liq_price, margin_usdt, leverage, entry_fee, slippage_usdt, usd_per_gbp,
                    status, fee_note, entry_candle_open, atr
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    mode,
                    symbol,
                    pos.side,
                    pos.qty,
                    pos.entry_time,
                    pos.entry_price,
                    pos.sl,
                    pos.tp,
                    pos.liq,
                    pos.margin_usdt,
                    pos.leverage,
                    pos.entry_fee,
                    pos.entry_slippage,
                    usd_per_gbp,
                    "open",
                    fee_note,
                    pos.entry_candle_open,
                    pos.atr,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def close_trade(self, trade_id: int, closed: dict) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE trades SET
                    exit_time=?, exit_price=?, gross_pnl_usdt=?, exit_fee=?, fees_usdt=?,
                    slippage_usdt=?, net_pnl_usdt=?, net_pnl_gbp=?, usd_per_gbp=?,
                    exit_reason=?, status='closed', fee_note=?
                WHERE id=?
                """,
                (
                    closed["exit_time"],
                    closed["exit_price"],
                    closed["gross_pnl_usdt"],
                    closed["exit_fee"],
                    closed["fees_usdt"],
                    closed["slippage_usdt"],
                    closed["net_pnl_usdt"],
                    closed["net_pnl_gbp"],
                    closed["usd_per_gbp"],
                    closed["exit_reason"],
                    closed["fee_note"],
                    trade_id,
                ),
            )
            self._conn.commit()

    def open_trade(self, mode: str) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM trades WHERE mode=? AND status='open' ORDER BY id DESC LIMIT 1",
                (mode,),
            ).fetchone()

    def list_trades(self, mode: str, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trades WHERE mode=? ORDER BY id DESC LIMIT ?",
                (mode, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def stats(self, mode: str) -> dict:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS n,
                    COALESCE(SUM(CASE WHEN net_pnl_usdt > 0 THEN 1 ELSE 0 END), 0) AS wins,
                    COALESCE(SUM(CASE WHEN net_pnl_usdt < 0 THEN 1 ELSE 0 END), 0) AS losses,
                    COALESCE(SUM(net_pnl_usdt), 0) AS net_usdt,
                    COALESCE(SUM(net_pnl_gbp), 0) AS net_gbp,
                    COALESCE(SUM(fees_usdt), 0) AS fees,
                    COALESCE(SUM(slippage_usdt), 0) AS slippage
                FROM trades WHERE mode=? AND status='closed'
                """,
                (mode,),
            ).fetchone()
        return dict(row) if row else {}

    def add_equity(self, mode: str, ts: int, equity_usdt: float, equity_gbp: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO equity(mode, ts, equity_usdt, equity_gbp) VALUES(?,?,?,?)",
                (mode, ts, equity_usdt, equity_gbp),
            )
            self._conn.commit()

    def equity(self, mode: str, limit: int = 2000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ts, equity_usdt, equity_gbp FROM equity
                WHERE mode=? ORDER BY id DESC LIMIT ?
                """,
                (mode, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]


def position_from_row(row: sqlite3.Row) -> Position:
    return Position(
        side=row["side"],
        qty=float(row["qty"]),
        entry_price=float(row["entry_price"]),
        entry_time=int(row["entry_time"]),
        entry_candle_open=int(row["entry_candle_open"] or 0),
        sl=float(row["stop_price"] or 0),
        tp=float(row["take_profit"] or 0),
        liq=float(row["liq_price"] or 0),
        margin_usdt=float(row["margin_usdt"] or 0),
        entry_fee=float(row["entry_fee"] or 0),
        entry_slippage=float(row["slippage_usdt"] or 0),
        leverage=int(row["leverage"] or 1),
        atr=float(row["atr"] or 0),
    )
