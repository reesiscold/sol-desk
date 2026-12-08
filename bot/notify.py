"""Telegram and ntfy.sh alerts. Both are optional and free.

Commands are accepted only from the private chat id in TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

import logging
import time

import httpx

from bot.config import Settings
from bot.fills import Position

log = logging.getLogger("sol_desk.notify")


def normalise_command(text: str) -> str:
    if not text:
        return ""
    token = text.strip().split()[0]
    if not token.startswith("/"):
        return ""
    name = token[1:]
    if "@" in name:
        name = name.split("@", 1)[0]
    return name.lower()


def chat_allowed(chat_id, chat_type, allowed: str) -> bool:
    if not allowed:
        return False
    return str(chat_id) == str(allowed) and (chat_type or "private") == "private"


def _gbp(usdt: float, usd_per_gbp: float) -> float:
    if not usd_per_gbp:
        return 0.0
    return usdt / usd_per_gbp


def _pair(usdt: float, usd_per_gbp: float) -> str:
    return f"{usdt:,.2f} USDT (£{_gbp(usdt, usd_per_gbp):,.2f})"


def entry_text(cfg: Settings, pos: Position, usd_per_gbp: float, mode_label: str) -> str:
    margin_gbp = pos.margin_usdt / usd_per_gbp if usd_per_gbp else 0.0
    return (
        f"SOL Desk — {pos.side} opened\n"
        f"{cfg.symbol} {cfg.timeframe} · {mode_label}\n"
        f"Fill {pos.entry_price:.4f}\n"
        f"Size {pos.qty:.2f} SOL\n"
        f"Margin £{margin_gbp:,.2f} ({pos.margin_usdt:,.2f} USDT)\n"
        f"Stop {pos.sl:.4f}\n"
        f"Target {pos.tp:.4f}\n"
        f"Entry fee {pos.entry_fee:,.2f} USDT"
    )


def exit_text(cfg: Settings, trade: dict, mode_label: str) -> str:
    reason = {
        "STOP": "stop-loss",
        "TAKE_PROFIT": "take-profit",
        "SIGNAL": "signal",
        "KILL_SWITCH": "daily loss limit",
        "LIQUIDATION": "liquidation",
        "MANUAL": "manual close",
    }.get(trade["exit_reason"], trade["exit_reason"])
    return (
        f"SOL Desk — {trade['side']} closed ({reason})\n"
        f"{cfg.symbol} {cfg.timeframe} · {mode_label}\n"
        f"Entry {trade['entry_price']:.4f} → exit {trade['exit_price']:.4f}\n"
        f"Gross {trade['gross_pnl_usdt']:,.2f} USDT\n"
        f"Fees {trade['fees_usdt']:,.2f} USDT\n"
        f"Slippage {trade['slippage_usdt']:,.2f} USDT\n"
        f"Net {_pair(trade['net_pnl_usdt'], trade['usd_per_gbp'])}"
    )


def kill_text(cfg: Settings) -> str:
    return (
        "SOL Desk — daily loss limit\n"
        f"Today's loss reached £{cfg.daily_max_loss_gbp:,.0f}. "
        "The open position was closed. New trades wait until the next London day."
    )


def status_text(snap: dict) -> str:
    pos = snap.get("position")
    if pos:
        held = (
            f"{pos['side']} {pos['qty']:.2f} SOL @ {pos['entry']:.4f}\n"
            f"Unrealised {_pair(snap['unrealised_usdt'], snap['fx']['usd_per_gbp'])}"
        )
    else:
        held = "Flat"
    state = "running" if snap.get("running") else "stopped"
    price = snap.get("price")
    price_s = f"{price:.4f}" if price else "—"
    return (
        f"SOL Desk status\n"
        f"{state} · {snap.get('mode')} · {snap.get('timeframe')}\n"
        f"Price {price_s}\n"
        f"{held}\n"
        f"Realised {_pair(snap.get('realised_usdt') or 0, snap['fx']['usd_per_gbp'])}\n"
        f"Today £{snap.get('daily_pnl_gbp') or 0:,.2f}\n"
        f"Win rate {snap.get('win_rate') or 0:.0%} over {snap.get('trades') or 0} trades"
    )


class Notifier:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._problem_open = False
        self._last_problem = 0.0

    @property
    def telegram_on(self) -> bool:
        return bool(self.settings.telegram_bot_token and self.settings.telegram_chat_id)

    @property
    def ntfy_on(self) -> bool:
        return bool(self.settings.ntfy_topic)

    def mode_label(self) -> str:
        return "simulation" if self.settings.mode == "sim" else "testnet"

    async def send(self, text: str) -> None:
        if self.telegram_on:
            await self._telegram("sendMessage", {"chat_id": self.settings.telegram_chat_id, "text": text[:4000]})
        if self.ntfy_on:
            await self._ntfy(text)

    async def problem(self, text: str) -> None:
        now = time.time()
        if self._problem_open and now - self._last_problem < 300:
            return
        self._problem_open = True
        self._last_problem = now
        await self.send("SOL Desk — problem\n" + text[:500])

    async def recovered(self, text: str) -> None:
        if not self._problem_open:
            return
        self._problem_open = False
        await self.send("SOL Desk — prices connected\n" + text[:500])

    async def get_updates(self, offset: int) -> list[dict]:
        if not self.telegram_on:
            return []
        data = await self._telegram(
            "getUpdates",
            {"timeout": 25, "offset": offset, "allowed_updates": ["message"]},
            timeout=40.0,
        )
        if not isinstance(data, dict):
            return None
        result = data.get("result") or []
        return result if isinstance(result, list) else []

    async def _telegram(self, method: str, payload: dict, timeout: float = 15.0) -> dict | None:
        token = self.settings.telegram_bot_token
        url = f"https://api.telegram.org/bot{token}/{method}"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload)
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Telegram %s failed: %s", method, exc.__class__.__name__)
            return None
        if response.status_code != 200 or not body.get("ok", False):
            desc = body.get("description", response.status_code) if isinstance(body, dict) else response.status_code
            log.warning("Telegram %s was rejected: %s", method, desc)
            return None
        return body

    async def _ntfy(self, text: str) -> None:
        url = f"{self.settings.ntfy_server}/{self.settings.ntfy_topic}"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    url,
                    content=text.encode("utf-8"),
                    headers={
                        "Title": "SOL Desk",
                        "Content-Type": "text/plain; charset=utf-8",
                    },
                )
            if response.status_code >= 300:
                log.warning("ntfy returned HTTP %s", response.status_code)
        except httpx.HTTPError as exc:
            log.warning("ntfy failed: %s", exc.__class__.__name__)
