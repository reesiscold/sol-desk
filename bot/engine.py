"""Live loop: prices, signals, simulated or paper fills, alerts."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time

import pandas as pd
from websockets.asyncio.client import connect

from bot import __version__
from bot.config import Settings
from bot.fills import unrealised
from bot.guard import MainnetTradingBlocked, public_market_endpoints
from bot.klines import Candle, MarketBlocked, fetch_exchange_filters, fetch_recent
from bot.notify import Notifier, entry_text, exit_text, kill_text, status_text
from bot.paper import PaperClient, PaperError
from bot.simulate import Book, close_position, fee_usdt, manual_close, plan_bar, prepare, step_bar, tick_protect
from bot.sizing import SymbolFilters, SOLUSDT_FILTERS, liquidation_price, position_quantity, protective_prices
from bot.storage import Store, position_from_row
from bot.fx import FxQuote, fetch_gbp_rate
from bot.fills import Position, fee_usdt as fill_fee
from bot.simulate import Action, london_day

log = logging.getLogger("sol_desk.engine")


class Engine:
    def __init__(self, settings: Settings, store: Store, notifier: Notifier):
        self.settings = settings
        self.store = store
        self.notifier = notifier
        self.book = Book(wallet_usdt=0.0)
        self.filters = SOLUSDT_FILTERS
        self.candles: list[Candle] = []
        self.forming: Candle | None = None
        self.price: float | None = None
        self.price_ms = 0
        self.running = False
        self.connected = False
        self.market_active = ""
        self.market_note = "Waiting for prices"
        self.last_error = ""
        self.fx = FxQuote(settings.fallback_usd_per_gbp, "fallback", 0.0)
        self.open_trade_id: int | None = None
        self.testnet_balance: float | None = None
        self._lock = asyncio.Lock()
        self._trade_op = asyncio.Lock()
        self._stop = asyncio.Event()
        self._reload = asyncio.Event()
        self._ready = False
        self._last_handled = 0
        self._paper: PaperClient | None = None
        self._leverage_ready = False
        self._kill_day = ""
        self._setup_lock = asyncio.Lock()

    async def run(self) -> None:
        await asyncio.to_thread(self._refresh_fx_sync)
        async with self._lock:
            self._load_book()
        await asyncio.gather(
            self._fx_loop(),
            self._market_loop(),
            self._telegram_loop(),
            self._status_loop(),
            self._testnet_watch_loop(),
            self._user_stream_loop(),
        )

    async def shutdown(self) -> None:
        self._stop.set()
        self._reload.set()
        if self._paper is not None:
            self._paper.close()
            self._paper = None

    async def start(self) -> str | None:
        if self.settings.mode == "testnet" and not (self.settings.api_key and self.settings.api_secret):
            return (
                "Testnet mode needs BINANCE_API_KEY and BINANCE_API_SECRET in .env. "
                "Use sim mode until you have paper keys."
            )
        async with self._lock:
            self.running = True
            self.book.last_event = "bot started — waiting for a closed candle"
        await self.notifier.send(
            f"SOL Desk started\n{self.settings.symbol} {self.settings.timeframe} · {self.notifier.mode_label()}"
        )
        return None

    async def stop(self) -> None:
        async with self._lock:
            self.running = False
            self.book.last_event = "bot stopped — an open stop and target stay active"
        await self.notifier.send("SOL Desk stopped\nNo new trades. An open stop and target stay active.")

    async def close_now(self) -> str | None:
        if self.price is None:
            return "There is no price yet, so the position cannot be closed."
        if self.settings.mode == "testnet":
            return await self._testnet_flatten("MANUAL")
        message = None
        async with self._lock:
            if self.book.position is None:
                return "No open position."
            now = int(time.time() * 1000)
            bucket = now - (now % self.settings.timeframe_ms())
            trade = manual_close(
                self.book,
                self.price,
                now,
                bucket,
                self.settings,
                self.fx.usd_per_gbp,
            )
            if trade:
                self._record_closed(trade)
                message = exit_text(self.settings, trade, self.notifier.mode_label())
        if message:
            await self.notifier.send(message)
        return None

    async def update_settings(self, new: Settings) -> None:
        reconnect = (
            new.timeframe != self.settings.timeframe
            or new.market_data != self.settings.market_data
            or new.mode != self.settings.mode
            or new.paper_rest_host != self.settings.paper_rest_host
            or new.symbol != self.settings.symbol
        )
        mode_changed = new.mode != self.settings.mode
        async with self._lock:
            self.settings = new
            self.notifier.settings = new
            if mode_changed or new.paper_rest_host != self.settings.paper_rest_host:
                self._leverage_ready = False
                if self._paper is not None:
                    self._paper.close()
                    self._paper = None
            if mode_changed:
                self.running = False
                self._load_book()
                self.book.last_event = "mode changed — press Start"
        if reconnect:
            self._reload.set()

    async def snapshot(self) -> dict:
        async with self._lock:
            return self._snapshot()

    async def candle_payload(self) -> dict:
        async with self._lock:
            return self._candle_payload()

    def _refresh_fx_sync(self) -> None:
        cached = self.store.get_kv("fx", "quote")
        quote = fetch_gbp_rate(self.settings.fallback_usd_per_gbp)
        if quote.source == "fallback" and isinstance(cached, dict):
            age = time.time() - float(cached.get("as_of") or 0)
            if age < 24 * 3600 and cached.get("usd_per_gbp"):
                self.fx = FxQuote(float(cached["usd_per_gbp"]), f"cached {cached.get('source')}", float(cached["as_of"]))
                return
        self.fx = quote
        if quote.source != "fallback":
            self.store.set_kv(
                "fx",
                "quote",
                {"usd_per_gbp": quote.usd_per_gbp, "source": quote.source, "as_of": quote.as_of},
            )

    def _load_book(self) -> None:
        mode = self.settings.mode
        rate = self.fx.usd_per_gbp or self.settings.fallback_usd_per_gbp
        wallet = self.store.get_kv(mode, "wallet_usdt")
        if wallet is None:
            wallet = float(self.settings.starting_balance_gbp) * rate
            self.store.set_kv(mode, "wallet_usdt", wallet)
        self.book = Book(
            wallet_usdt=float(wallet),
            cooldown_until_ms=int(self.store.get_kv(mode, "cooldown_until_ms") or 0),
            daily_realised=dict(self.store.get_kv(mode, "daily_realised") or {}),
            last_event="Waiting for a closed candle",
        )
        row = self.store.open_trade(mode)
        if row is not None:
            self.book.position = position_from_row(row)
            self.open_trade_id = int(row["id"])
        else:
            self.book.position = None
            self.open_trade_id = None
        self._ready = True

    def _persist_book(self) -> None:
        mode = self.settings.mode
        self.store.set_kv(mode, "wallet_usdt", self.book.wallet_usdt)
        self.store.set_kv(mode, "cooldown_until_ms", self.book.cooldown_until_ms)
        self.store.set_kv(mode, "daily_realised", self.book.daily_realised)

    def _record_closed(self, trade: dict) -> None:
        if self.open_trade_id:
            self.store.close_trade(self.open_trade_id, trade)
            self.open_trade_id = None
        self._persist_book()

    def _record_open(self, fee_note: str) -> None:
        if self.book.position is None or self.open_trade_id:
            return
        self.open_trade_id = self.store.insert_open_trade(
            self.settings.mode,
            self.settings.symbol,
            self.book.position,
            self.fx.usd_per_gbp,
            fee_note,
        )
        self._persist_book()

    async def _fx_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.fx_refresh_seconds)
                return
            except asyncio.TimeoutError:
                pass
            await asyncio.to_thread(self._refresh_fx_sync)

    async def _telegram_loop(self) -> None:
        from bot.notify import chat_allowed, normalise_command

        offset = 0
        while not self._stop.is_set():
            if not self.notifier.telegram_on:
                await asyncio.sleep(2)
                continue
            updates = await self.notifier.get_updates(offset)
            if updates is None:
                await asyncio.sleep(5)
                continue
            for update in updates:
                offset = int(update.get("update_id", offset)) + 1
                message = update.get("message") or {}
                chat = message.get("chat") or {}
                if not chat_allowed(chat.get("id"), chat.get("type"), self.settings.telegram_chat_id):
                    continue
                command = normalise_command(message.get("text") or "")
                await self._telegram_command(command)

    async def _telegram_command(self, command: str) -> None:
        if command == "start":
            error = await self.start()
            if error:
                await self.notifier.send(error)
        elif command == "stop":
            await self.stop()
        elif command == "close":
            error = await self.close_now()
            if error:
                await self.notifier.send(error)
        elif command in {"status", "pnl", "positions", "help"}:
            snap = await self.snapshot()
            await self.notifier.send(_command_reply(command, snap))

    async def _status_loop(self) -> None:
        while not self._stop.is_set():
            minutes = self.settings.status_minutes
            wait = 60 if minutes <= 0 else minutes * 60
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=wait)
                return
            except asyncio.TimeoutError:
                pass
            if self.settings.status_minutes <= 0:
                continue
            snap = await self.snapshot()
            await self.notifier.send(status_text(snap))

    async def _market_loop(self) -> None:
        backoff = 2
        while not self._stop.is_set():
            self._reload.clear()
            try:
                await self._market_session()
                backoff = 2
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
                log.warning("market session ended: %s", exc)
                await self.notifier.problem(self.last_error)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                    return
                except asyncio.TimeoutError:
                    pass
                backoff = min(30, backoff * 2)

    async def _market_session(self) -> None:
        sources = [self.settings.market_data]
        if self.settings.market_data == "mainnet":
            sources.append("testnet")
        last_error: Exception | None = None
        chosen = ""
        candles: list[Candle] = []
        for source in sources:
            try:
                candles = await asyncio.to_thread(
                    fetch_recent, source, self.settings.symbol, self.settings.timeframe, 500
                )
                raw_filters = await asyncio.to_thread(fetch_exchange_filters, source, self.settings.symbol)
                if raw_filters:
                    self.filters = SymbolFilters(**raw_filters)
                chosen = source
                break
            except (MarketBlocked, OSError, ValueError) as exc:
                last_error = exc
                log.warning("%s prices failed: %s", source, exc)
        if not chosen:
            raise MarketBlocked(str(last_error or "no market data"))
        self.market_active = chosen
        if chosen != self.settings.market_data:
            self.market_note = (
                f"Configured {self.settings.market_data} prices failed ({last_error}). "
                f"Using {chosen} public prices. Paper-exchange prices can differ from the real market."
            )
        elif chosen == "mainnet":
            self.market_note = "Public mainnet prices (read-only). Orders are never sent there."
        else:
            self.market_note = "Paper-exchange prices. These can differ from the real SOL market."
        async with self._lock:
            self.candles = candles[-2000:]
            self._last_handled = self.candles[-1].open_time if self.candles else 0
            if self.candles:
                self.price = self.candles[-1].close
                self.price_ms = self.candles[-1].close_time
        self.connected = True
        self.last_error = ""
        await self.notifier.recovered(self.market_note)
        base = public_market_endpoints(chosen)["market_ws"]
        symbol = self.settings.symbol.lower()
        url = f"{base}/stream?streams={symbol}@kline_{self.settings.timeframe}/{symbol}@aggTrade"
        async with connect(url, open_timeout=15, ping_interval=20, ping_timeout=20) as ws:
            ticker = asyncio.create_task(self._ticker_loop(chosen))
            try:
                while not self._stop.is_set() and not self._reload.is_set():
                    recv_task = asyncio.create_task(ws.recv())
                    reload_task = asyncio.create_task(self._reload.wait())
                    stop_task = asyncio.create_task(self._stop.wait())
                    done, pending = await asyncio.wait(
                        {recv_task, reload_task, stop_task},
                        timeout=30,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    if stop_task in done or self._stop.is_set():
                        return
                    if reload_task in done or self._reload.is_set():
                        return
                    if recv_task not in done:
                        self.connected = False
                        raise RuntimeError("Price stream went quiet for 30 seconds.")
                    self.connected = True
                    await self._on_ws(recv_task.result())
            finally:
                ticker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ticker

    async def _ticker_loop(self, source: str) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(8)
            try:
                price = await asyncio.to_thread(self._ticker_price, source)
            except Exception:
                continue
            if price:
                await self._on_price(price, int(time.time() * 1000))

    def _ticker_price(self, source: str) -> float | None:
        import httpx

        from bot.guard import assert_public_market_request

        base = public_market_endpoints(source)["rest"]
        url = f"{base}/fapi/v1/ticker/price"
        assert_public_market_request("GET", url)
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            response = client.get(url, params={"symbol": self.settings.symbol})
        if response.status_code != 200:
            return None
        return float(response.json()["price"])

    async def _on_ws(self, raw: str) -> None:
        message = json.loads(raw)
        data = message.get("data", message)
        kind = data.get("e")
        if kind == "aggTrade":
            await self._on_price(float(data["p"]), int(data.get("T") or time.time() * 1000))
        elif kind == "kline":
            bar = data["k"]
            candle = Candle(
                open_time=int(bar["t"]),
                open=float(bar["o"]),
                high=float(bar["h"]),
                low=float(bar["l"]),
                close=float(bar["c"]),
                volume=float(bar["v"]),
                close_time=int(bar["T"]),
            )
            if bar.get("x"):
                await self._on_closed(candle)
            else:
                self.forming = candle
                await self._on_price(candle.close, int(bar["T"]))

    async def _on_price(self, price: float, ts: int) -> None:
        self.price = price
        self.price_ms = ts
        if self.settings.mode != "sim" or not self._ready:
            return
        message = None
        kill = False
        async with self._lock:
            if self.book.position is None:
                return
            bucket = ts - (ts % self.settings.timeframe_ms())
            trade = tick_protect(
                self.book,
                price,
                bucket,
                ts,
                self.settings,
                self.fx.usd_per_gbp,
            )
            if trade:
                self._record_closed(trade)
                message = exit_text(self.settings, trade, self.notifier.mode_label())
                kill = trade["exit_reason"] == "KILL_SWITCH"
                self._equity_point(ts)
                log.info("%s", self.book.last_event)
        if message:
            await self.notifier.send(message)
        if kill:
            await self._notify_kill()

    async def _on_closed(self, candle: Candle) -> None:
        row = None
        async with self._lock:
            if self.candles and candle.open_time == self.candles[-1].open_time:
                self.candles[-1] = candle
            elif not self.candles or candle.open_time > self.candles[-1].open_time:
                self.candles.append(candle)
            self.candles = self.candles[-2000:]
            self.forming = None
            self.price = candle.close
            self.price_ms = candle.close_time
            if candle.open_time <= self._last_handled or not self._ready:
                self._last_handled = max(self._last_handled, candle.open_time)
                return
            self._last_handled = candle.open_time
            row = self._feature_row()
        if row is None:
            return
        if self.settings.mode == "sim":
            await self._sim_bar(row)
        else:
            await self._testnet_bar(row)

    def _feature_row(self) -> dict | None:
        if len(self.candles) < 5:
            return None
        frame = pd.DataFrame(
            {
                "open_time": [c.open_time for c in self.candles],
                "open": [c.open for c in self.candles],
                "high": [c.high for c in self.candles],
                "low": [c.low for c in self.candles],
                "close": [c.close for c in self.candles],
                "volume": [c.volume for c in self.candles],
                "close_time": [c.close_time for c in self.candles],
            }
        )
        featured = prepare(frame, self.settings)
        from bot.simulate import _row_dict

        return _row_dict(featured.iloc[-1])

    async def _sim_bar(self, row: dict) -> None:
        messages: list[str] = []
        kill = False
        async with self._lock:
            closed = step_bar(
                self.book,
                row,
                self.settings,
                self.fx.usd_per_gbp,
                self.filters,
                entries_enabled=self.running,
            )
            for trade in closed:
                self._record_closed(trade)
                messages.append(exit_text(self.settings, trade, "simulation"))
                if trade["exit_reason"] == "KILL_SWITCH":
                    kill = True
            if self.book.position is not None and self.open_trade_id is None:
                self._record_open("simulated taker")
                messages.append(entry_text(self.settings, self.book.position, self.fx.usd_per_gbp, "simulation"))
            self._equity_point(int(row["close_time"]))
            log.info("%s", self.book.last_event)
        for text in messages:
            await self.notifier.send(text)
        if kill:
            await self._notify_kill()

    async def _notify_kill(self) -> None:
        day = london_day(int(time.time() * 1000))
        if self._kill_day == day:
            return
        self._kill_day = day
        await self.notifier.send(kill_text(self.settings))

    async def _testnet_bar(self, row: dict) -> None:
        async with self._lock:
            plan = plan_bar(
                self.book,
                row,
                self.settings,
                self.fx.usd_per_gbp,
                entries_enabled=self.running,
            )
            note = plan.note
            actions = list(plan.actions)
        if not actions:
            async with self._lock:
                self.book.last_event = note or self.book.last_event
            return
        for action in actions:
            if action.kind == "exit":
                await self._testnet_flatten(action.reason)
            elif action.kind == "enter":
                await self._testnet_enter(row, action.side)

    async def _ensure_paper(self) -> PaperClient:
        async with self._setup_lock:
            return await self._ensure_paper_locked()

    async def _ensure_paper_locked(self) -> PaperClient:
        if self._paper is None:
            self._paper = PaperClient(
                self.settings.paper_rest_host,
                self.settings.api_key,
                self.settings.api_secret,
            )
        if not self._leverage_ready:
            client = self._paper
            await asyncio.to_thread(client.sync_time)
            await asyncio.to_thread(client.set_one_way)
            await asyncio.to_thread(client.set_isolated, self.settings.symbol)
            await asyncio.to_thread(client.set_leverage, self.settings.symbol, int(self.settings.leverage))
            self._leverage_ready = True
        return self._paper

    async def _testnet_enter(self, row: dict, side: str) -> None:
        async with self._trade_op:
            async with self._lock:
                from bot.simulate import can_open

                ok, why = can_open(self.book, row, self.settings, self.fx.usd_per_gbp)
                if not ok or self.book.position is not None:
                    self.book.last_event = f"{side.upper()} skipped — {why or 'position already open'}"
                    return
            filled = False
            filled_qty = 0.0
            client: PaperClient | None = None
            try:
                client = await self._ensure_paper()
                qty, note = position_quantity(
                    margin_gbp=self.settings.margin_per_trade_gbp,
                    usd_per_gbp=self.fx.usd_per_gbp,
                    leverage=self.settings.leverage,
                    price=float(row["close"]),
                    filters=self.filters,
                )
                if qty <= 0:
                    async with self._lock:
                        self.book.last_event = f"{side.upper()} skipped — {note or 'quantity rounds to zero'}"
                    return
                order_side = "BUY" if side == "long" else "SELL"
                order = await asyncio.to_thread(
                    client.market, self.settings.symbol, order_side, qty, self.filters.step_size
                )
                filled = True
                fill = float(order.get("avgPrice") or 0) or float(row["close"])
                filled_qty = float(order.get("executedQty") or qty)
                atr_value = float(row["stop_atr"] or 0)
                prices = protective_prices(
                    side=side,
                    entry=fill,
                    atr_value=atr_value,
                    tick=self.filters.tick_size,
                    stop_mode=self.settings.stop_mode,
                    target_mode=self.settings.target_mode,
                    stop_atr_mult=self.settings.stop_atr_mult,
                    target_atr_mult=self.settings.target_atr_mult,
                    stop_percent=self.settings.stop_percent,
                    target_percent=self.settings.target_percent,
                )
                if prices is None:
                    raise PaperError("Stop and target could not be priced. Flattening.")
                sl, tp = prices
                exit_side = "SELL" if side == "long" else "BUY"
                await asyncio.to_thread(
                    client.protection,
                    self.settings.symbol,
                    exit_side,
                    "STOP_MARKET",
                    sl,
                    self.filters.tick_size,
                    filled_qty,
                    self.filters.step_size,
                )
                if tp > 0:
                    await asyncio.to_thread(
                        client.protection,
                        self.settings.symbol,
                        exit_side,
                        "TAKE_PROFIT_MARKET",
                        tp,
                        self.filters.tick_size,
                        filled_qty,
                        self.filters.step_size,
                    )
            except (PaperError, MainnetTradingBlocked) as exc:
                self.last_error = str(exc)
                await self.notifier.problem(str(exc))
                if filled and client is not None:
                    await self._emergency_flatten(client, side, filled_qty)
                else:
                    await self._flatten_quiet()
                return
            except Exception as exc:
                self.last_error = str(exc)
                await self.notifier.problem(str(exc))
                if filled and client is not None:
                    await self._emergency_flatten(client, side, filled_qty)
                return
            entry_fee = fill_fee(fill, filled_qty, self.settings.taker_fee_rate)
            pos = Position(
                side=side,
                qty=filled_qty,
                entry_price=fill,
                entry_time=int(row["close_time"]),
                entry_candle_open=int(row["open_time"]),
                sl=sl,
                tp=tp,
                liq=liquidation_price(side, fill, self.settings.leverage, self.settings.maintenance_margin_rate),
                margin_usdt=float(self.settings.margin_per_trade_gbp) * self.fx.usd_per_gbp,
                entry_fee=entry_fee,
                entry_slippage=abs(fill - float(row["close"])) * filled_qty,
                leverage=int(self.settings.leverage),
                atr=atr_value,
            )
            async with self._lock:
                self.book.wallet_usdt -= entry_fee
                self.book.position = pos
                self.book.last_event = f"entered {side}" + (f" ({note})" if note else "")
                self._record_open("estimated taker" if entry_fee else "exchange")
                text = entry_text(self.settings, pos, self.fx.usd_per_gbp, "testnet")
            log.info("%s", self.book.last_event)
            await self.notifier.send(text)

    async def _emergency_flatten(self, client: PaperClient, side: str, qty: float) -> None:
        exit_side = "SELL" if side == "long" else "BUY"
        try:
            await asyncio.to_thread(client.cancel_all, self.settings.symbol)
            if qty > 0:
                await asyncio.to_thread(
                    client.market, self.settings.symbol, exit_side, qty, self.filters.step_size, True
                )
        except Exception as exc:
            self.last_error = f"Could not flatten after a failed entry: {exc}"
            await self.notifier.problem(self.last_error)

    async def _flatten_quiet(self) -> None:
        if self._paper is None:
            return
        try:
            await asyncio.to_thread(self._paper.cancel_all, self.settings.symbol)
        except PaperError:
            pass

    async def _testnet_flatten(self, reason: str) -> str | None:
        async with self._trade_op:
            async with self._lock:
                pos = self.book.position
                if pos is None:
                    return "No open position."
                qty = pos.qty
                side = pos.side
            try:
                client = await self._ensure_paper()
                await asyncio.to_thread(client.cancel_all, self.settings.symbol)
                exit_side = "SELL" if side == "long" else "BUY"
                order = await asyncio.to_thread(
                    client.market,
                    self.settings.symbol,
                    exit_side,
                    qty,
                    self.filters.step_size,
                    True,
                )
                fill = float(order.get("avgPrice") or 0) or float(self.price or 0)
            except Exception as exc:
                self.last_error = str(exc)
                await self.notifier.problem(f"Could not close the testnet position: {exc}")
                return str(exc)
            await self._book_exit(reason, fill, "estimated taker")
            return None

    async def _book_exit(self, reason: str, fill: float, fee_note: str) -> None:
        kill = False
        text = ""
        async with self._lock:
            if self.book.position is None:
                return
            now = int(time.time() * 1000)
            bucket = now - (now % self.settings.timeframe_ms())
            trade = close_position(
                self.book,
                self.book.position,
                Action("exit", reason, fill, False),
                exit_open_time=bucket,
                close_time=now,
                cfg=self.settings,
                usd_per_gbp=self.fx.usd_per_gbp,
                fee_note=fee_note,
            )
            self._record_closed(trade)
            self._equity_point(now)
            text = exit_text(self.settings, trade, self.notifier.mode_label())
            kill = reason == "KILL_SWITCH"
            log.info("%s", self.book.last_event)
        await self.notifier.send(text)
        if kill:
            await self._notify_kill()

    async def _testnet_watch_loop(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(4)
            if self.settings.mode != "testnet" or not self.settings.api_key:
                continue
            if self._paper is None or self.book.position is None:
                continue
            try:
                rows = await asyncio.to_thread(self._paper.position_risk, self.settings.symbol)
                balance = await asyncio.to_thread(self._paper.usdt_balance)
            except Exception as exc:
                self.last_error = str(exc)
                continue
            self.testnet_balance = balance
            amt = 0.0
            exchange_liq = None
            for row in rows:
                if row.get("symbol") == self.settings.symbol:
                    amt = float(row.get("positionAmt") or 0)
                    exchange_liq = row.get("liquidationPrice")
            if exchange_liq and self.book.position is not None:
                try:
                    self.book.position.liq = float(exchange_liq)
                except (TypeError, ValueError):
                    pass
            if abs(amt) >= self.filters.min_qty / 2:
                continue
            async with self._trade_op:
                if self.book.position is None:
                    continue
                fill, reason = await self._infer_exit_fill()
                await self._book_exit(reason, fill, "estimated taker")

    async def _infer_exit_fill(self) -> tuple[float, str]:
        pos = self.book.position
        assert pos is not None
        fill = self.price or pos.entry_price
        reason = "STOP" if abs(fill - pos.sl) <= abs(fill - pos.tp) else "TAKE_PROFIT"
        if self._paper is None:
            return fill, reason
        try:
            trades = await asyncio.to_thread(self._paper.recent_trades, self.settings.symbol)
        except PaperError:
            return fill, reason
        if trades:
            last = trades[-1]
            try:
                fill = float(last.get("price") or fill)
            except (TypeError, ValueError):
                pass
        if pos.liq and abs(fill - pos.liq) < abs(fill - pos.sl):
            reason = "LIQUIDATION"
        elif abs(fill - pos.sl) <= abs(fill - pos.tp):
            reason = "STOP"
        else:
            reason = "TAKE_PROFIT"
        return fill, reason

    async def _user_stream_loop(self) -> None:
        """Best-effort paper user-data stream. REST polling still closes trades if this drops."""
        backoff = 5
        while not self._stop.is_set():
            if self.settings.mode != "testnet" or not (self.settings.api_key and self.settings.api_secret):
                await asyncio.sleep(2)
                continue
            try:
                client = await self._ensure_paper()
                key = await asyncio.to_thread(client.listen_key)
                if not key:
                    raise PaperError("No listen key.")
                url = f"{client.endpoints['user_ws']}/ws/{key}"
                if not _paper_stream(url):
                    raise MainnetTradingBlocked(
                        "Refusing a user stream that is not on a paper host."
                    )
                async with connect(url, open_timeout=15, ping_interval=20, ping_timeout=20) as ws:
                    keepalive = asyncio.create_task(self._keepalive_listen_key())
                    try:
                        while not self._stop.is_set():
                            raw = await asyncio.wait_for(ws.recv(), timeout=60 * 25)
                            await self._on_user_event(raw)
                    finally:
                        keepalive.cancel()
                backoff = 5
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.info("paper user stream paused: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(60, backoff * 2)

    async def _keepalive_listen_key(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(25 * 60)
            if self._paper is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self._paper.keepalive)

    async def _on_user_event(self, raw: str) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if event.get("e") != "ORDER_TRADE_UPDATE":
            return
        order = event.get("o") or {}
        if order.get("X") != "FILLED":
            return
        reduce = order.get("R") is True or str(order.get("R")).lower() == "true" or order.get("cp") is True
        if not reduce:
            return
        kind = order.get("o") or ""
        if kind == "TAKE_PROFIT_MARKET":
            reason = "TAKE_PROFIT"
        elif kind == "STOP_MARKET":
            reason = "STOP"
        else:
            reason = "MANUAL"
        async with self._trade_op:
            if self.book.position is None:
                return
            fill = float(order.get("ap") or order.get("L") or self.price or 0)
            await self._book_exit(reason, fill, "exchange")

    def _equity_point(self, ts: int) -> None:
        mark = 0.0
        est = 0.0
        if self.book.position is not None and self.price:
            mark = unrealised(self.book.position, self.price)
            est = fee_usdt(self.price, self.book.position.qty, self.settings.taker_fee_rate)
        equity = self.book.wallet_usdt + mark - est
        rate = self.fx.usd_per_gbp or self.settings.fallback_usd_per_gbp
        self.store.add_equity(self.settings.mode, ts, equity, equity / rate)

    def _snapshot(self) -> dict:
        rate = self.fx.usd_per_gbp or self.settings.fallback_usd_per_gbp
        stats = self.store.stats(self.settings.mode)
        trades = int(stats.get("n") or 0)
        wins = int(stats.get("wins") or 0)
        unreal = 0.0
        est_fee = 0.0
        position = None
        if self.book.position is not None and self.price:
            pos = self.book.position
            unreal = unrealised(pos, self.price)
            est_fee = fee_usdt(self.price, pos.qty, self.settings.taker_fee_rate)
            position = {
                "side": pos.side,
                "qty": pos.qty,
                "entry": pos.entry_price,
                "sl": pos.sl,
                "tp": pos.tp,
                "liq": pos.liq,
                "unrealised_usdt": unreal,
                "est_exit_fee": est_fee,
                "entry_fee": pos.entry_fee,
                "margin_usdt": pos.margin_usdt,
                "margin_gbp": pos.margin_usdt / rate,
                "opened_at": pos.entry_time,
                "leverage": pos.leverage,
            }
        equity = self.book.wallet_usdt + unreal - est_fee
        day = london_day(int(time.time() * 1000))
        daily = float(self.book.daily_realised.get(day, 0.0))
        if self.book.position is not None:
            daily_mark = daily + unreal - est_fee
        else:
            daily_mark = daily
        tf = self.settings.timeframe_ms()
        now = int(time.time() * 1000)
        next_close = (now // tf + 1) * tf
        left = 0
        if now < self.book.cooldown_until_ms:
            left = max(1, -(-(self.book.cooldown_until_ms - now) // tf))
        notional = float(self.settings.margin_per_trade_gbp) * rate * self.settings.leverage
        round_fee = notional * self.settings.taker_fee_rate * 2
        round_slip = notional * (self.settings.slippage_bps / 10_000.0) * 2
        margin_usdt = float(self.settings.margin_per_trade_gbp) * rate
        return {
            "version": __version__,
            "running": self.running,
            "mode": self.settings.mode,
            "symbol": self.settings.symbol,
            "timeframe": self.settings.timeframe,
            "price": self.price,
            "connected": self.connected,
            "market_active": self.market_active,
            "market_note": self.market_note,
            "last_error": self.last_error,
            "last_event": self.book.last_event,
            "fx": {
                "usd_per_gbp": rate,
                "source": self.fx.source,
                "label": f"1 GBP = {rate:.4f} USD",
            },
            "position": position,
            "realised_usdt": float(stats.get("net_usdt") or 0),
            "realised_gbp": float(stats.get("net_gbp") or 0),
            "unrealised_usdt": unreal,
            "unrealised_gbp": unreal / rate,
            "equity_usdt": equity,
            "equity_gbp": equity / rate,
            "wins": wins,
            "losses": int(stats.get("losses") or 0),
            "trades": trades,
            "win_rate": (wins / trades) if trades else 0.0,
            "fees_usdt": float(stats.get("fees") or 0) + (self.book.position.entry_fee if self.book.position else 0),
            "fees_gbp": (float(stats.get("fees") or 0) + (self.book.position.entry_fee if self.book.position else 0)) / rate,
            "slippage_usdt": float(stats.get("slippage") or 0),
            "daily_pnl_usdt": daily_mark,
            "daily_pnl_gbp": daily_mark / rate,
            "daily_limit_gbp": self.settings.daily_max_loss_gbp,
            "kill_switch": bool(self.settings.daily_max_loss_gbp) and daily_mark <= -self.settings.daily_max_loss_gbp * rate,
            "cooldown_candles_left": left,
            "next_candle_ms": next_close - now,
            "wallet_usdt": self.book.wallet_usdt,
            "wallet_gbp": self.book.wallet_usdt / rate,
            "testnet_balance": self.testnet_balance,
            "telegram": self.notifier.telegram_on,
            "ntfy": self.notifier.ntfy_on,
            "lan_mode": self.settings.lan_mode,
            "indicators": _indicators_from_candles(self.candles, self.settings),
            "cost_hint": {
                "round_trip_fee_usdt": round_fee,
                "round_trip_fee_gbp": round_fee / rate,
                "round_trip_slippage_usdt": round_slip,
                "margin_pct": (round_fee / margin_usdt * 100) if margin_usdt else 0,
            },
        }

    def _candle_payload(self) -> dict:
        if not self.candles:
            return {"candles": [], "line": [], "markers": []}
        frame = pd.DataFrame(
            {
                "open_time": [c.open_time for c in self.candles],
                "open": [c.open for c in self.candles],
                "high": [c.high for c in self.candles],
                "low": [c.low for c in self.candles],
                "close": [c.close for c in self.candles],
                "volume": [c.volume for c in self.candles],
                "close_time": [c.close_time for c in self.candles],
            }
        )
        featured = prepare(frame, self.settings).tail(300)
        candles = []
        line = []
        ribbons = {name: [] for name in ("ribbon_1", "ribbon_2", "ribbon_3", "ribbon_4", "ribbon_5")}
        for _, row in featured.iterrows():
            t = int(row["open_time"]) // 1000
            surge = str(row["surge"]) if "surge" in row and row["surge"] == row["surge"] else "chop"
            paint = {"bullish": "#3ecf8e", "bearish": "#ff6b7d"}.get(surge, "#8b97a8")
            candles.append(
                {
                    "time": t,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "color": paint,
                    "wickColor": paint,
                    "borderColor": paint,
                    "surge": surge,
                }
            )
            for name in ribbons:
                value = row.get(name)
                if value == value:
                    ribbons[name].append({"time": t, "value": float(value)})
            at = row["at"]
            if at == at:  # not NaN
                line.append({"time": t, "value": float(at)})
        if self.forming is not None:
            candles.append(
                {
                    "time": self.forming.open_time // 1000,
                    "open": self.forming.open,
                    "high": self.forming.high,
                    "low": self.forming.low,
                    "close": self.forming.close,
                }
            )
        markers = []
        for trade in self.store.list_trades(self.settings.mode, limit=80):
            if trade.get("entry_candle_open"):
                markers.append(
                    {
                        "time": int(trade["entry_candle_open"]) // 1000,
                        "position": "belowBar" if trade["side"] == "long" else "aboveBar",
                        "color": "#3ecf8e" if trade["side"] == "long" else "#ffb020",
                        "shape": "arrowUp" if trade["side"] == "long" else "arrowDown",
                        "text": "Long" if trade["side"] == "long" else "Short",
                    }
                )
            if trade.get("status") == "closed" and trade.get("exit_time"):
                # Sit the exit on its own candle open, estimated from the exit time.
                exit_open = int(trade["exit_time"]) - (int(trade["exit_time"]) % self.settings.timeframe_ms())
                win = (trade.get("net_pnl_usdt") or 0) > 0
                markers.append(
                    {
                        "time": exit_open // 1000,
                        "position": "aboveBar" if trade["side"] == "long" else "belowBar",
                        "color": "#3ecf8e" if win else "#ff6b7d",
                        "shape": "circle",
                        "text": trade.get("exit_reason") or "exit",
                    }
                )
        markers.sort(key=lambda item: item["time"])
        # lightweight-charts keeps one marker per timestamp. Merge duplicates.
        merged = []
        for marker in markers:
            if merged and merged[-1]["time"] == marker["time"]:
                merged[-1]["text"] = merged[-1]["text"] + " / " + marker["text"]
            else:
                merged.append(marker)
        return {"candles": candles, "line": line, "ribbons": ribbons, "markers": merged, "indicators": _indicators_from_frame(featured)}


def _indicators_from_candles(candles, cfg) -> dict:
    if len(candles) < 30:
        return {"alphatrend": "warming", "trend_surge": "warming", "strength": None, "ready": False}
    import pandas as pd

    from bot.simulate import prepare

    frame = pd.DataFrame(
        {
            "open_time": [c.open_time for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
            "close_time": [c.close_time for c in candles],
        }
    )
    return _indicators_from_frame(prepare(frame, cfg))


def _indicators_from_frame(featured) -> dict:
    row = featured.iloc[-1]
    at = row.get("at")
    lag = row.get("at_lag2")
    if at == at and lag == lag:
        alphatrend = "green" if float(at) > float(lag) else "red"
    else:
        alphatrend = "warming"
    surge = str(row.get("surge") or "chop")
    strength = row.get("surge_strength")
    strength_v = float(strength) if strength == strength else None
    return {
        "alphatrend": alphatrend,
        "trend_surge": surge,
        "strength": strength_v,
        "ready": alphatrend == "green" and surge == "bullish",
        "label": "Trend Surge (reimplementation of GapAlgo's published logic)",
    }


def _command_reply(command: str, snap: dict) -> str:
    if command == "help":
        return (
            "Commands: /status /pnl /positions /start /stop /close\n"
            "Only this private chat is accepted. /start begins trading on the computer that is running the desk."
        )
    if command == "pnl":
        return (
            f"Realised {snap['realised_usdt']:.2f} USDT (£{snap['realised_gbp']:.2f})\n"
            f"Unrealised {snap['unrealised_usdt']:.2f} USDT (£{snap['unrealised_gbp']:.2f})\n"
            f"Today £{snap['daily_pnl_gbp']:.2f}"
        )
    if command == "positions":
        pos = snap.get("position")
        if not pos:
            return "No open position."
        return (
            f"{pos['side']} {pos['qty']:.2f} SOL\n"
            f"Entry {pos['entry']:.4f}\n"
            f"Stop {pos['sl']:.4f}  target {pos['tp']:.4f}\n"
            f"Unrealised {pos['unrealised_usdt']:.2f} USDT"
        )
    return status_text(snap)


def _paper_stream(url: str) -> bool:
    host = url.split("/")[2] if "://" in url else ""
    return host in {"stream.binancefuture.com", "demo-fstream.binance.com"}
