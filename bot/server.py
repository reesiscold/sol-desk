"""Local dashboard API. LAN mode asks for the PIN on every data and control route."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from bot.auth import Gate
from bot.config import Settings, save_settings, settings_from_public
from bot.engine import Engine
from bot.notify import Notifier
from bot.paths import WEB_DIR
from bot.storage import Store

log = logging.getLogger("sol_desk.server")

PUBLIC_API = {"/api/health", "/api/auth/status", "/api/auth/login"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

FIELDS = [
    {"key": "mode", "label": "Mode", "type": "select", "options": ["sim", "testnet"], "help": "sim needs no keys. testnet sends paper orders only."},
    {"key": "timeframe", "label": "Candle", "type": "select", "options": ["1m", "3m", "5m", "15m", "30m", "1h"], "help": "Signals use closed candles. Default is 5m."},
    {"key": "market_data", "label": "Prices", "type": "select", "options": ["mainnet", "testnet"], "help": "mainnet is read-only public prices. Orders never follow this."},
    {"key": "paper_rest_host", "label": "Paper host", "type": "select", "options": ["testnet.binancefuture.com", "demo-fapi.binance.com"], "help": "Only these two hosts can receive orders."},
    {"key": "margin_per_trade_gbp", "label": "Margin £", "type": "number", "step": "50", "min": "1", "max": "100000"},
    {"key": "leverage", "label": "Leverage", "type": "number", "step": "1", "min": "1", "max": "20"},
    {"key": "max_open_positions", "label": "Max positions", "type": "select", "options": ["0", "1"], "help": "0 blocks new entries. This strategy holds one position."},
    {"key": "stop_mode", "label": "Stop", "type": "select", "options": ["atr", "percent"]},
    {"key": "entry_mode", "label": "Entry", "type": "select", "options": ["trend_surge", "crossover"], "help": "trend_surge needs AlphaTrend green and Trend Surge bullish."},
    {"key": "target_mode", "label": "Target", "type": "select", "options": ["off", "atr", "percent"], "help": "off lets AlphaTrend's sell close the trade. The ATR stop stays on."},
    {"key": "surge_fast", "label": "Trend Surge fast EMA", "type": "number", "step": "1", "min": "2", "max": "200"},
    {"key": "surge_slow", "label": "Trend Surge slow EMA", "type": "number", "step": "1", "min": "3", "max": "400"},
    {"key": "surge_chop_sensitivity", "label": "Chop sensitivity", "type": "number", "step": "0.05", "min": "0.05", "max": "5"},
    {"key": "stop_atr_mult", "label": "Stop ATR ×", "type": "number", "step": "0.1", "min": "0.1", "max": "20"},
    {"key": "target_atr_mult", "label": "Target ATR ×", "type": "number", "step": "0.1", "min": "0.1", "max": "20"},
    {"key": "stop_percent", "label": "Stop %", "type": "number", "step": "0.1", "min": "0.05", "max": "20"},
    {"key": "target_percent", "label": "Target %", "type": "number", "step": "0.1", "min": "0.05", "max": "50"},
    {"key": "cooldown_candles", "label": "Cooldown candles", "type": "number", "step": "1", "min": "0", "max": "500", "help": "On 5m, 3 candles is 15 minutes."},
    {"key": "daily_max_loss_gbp", "label": "Daily loss limit £", "type": "number", "step": "10", "min": "0", "max": "1000000", "help": "0 turns the kill switch off."},
    {"key": "taker_fee_rate", "label": "Taker fee rate", "type": "number", "step": "0.0001", "min": "0", "max": "0.01", "help": "0.0005 is 0.05% per fill."},
    {"key": "slippage_bps", "label": "Slippage bps", "type": "number", "step": "0.5", "min": "0", "max": "100"},
    {"key": "allow_shorts", "label": "Allow shorts", "type": "bool"},
    {"key": "alphatrend_period", "label": "AlphaTrend period", "type": "number", "step": "1", "min": "1", "max": "200"},
    {"key": "alphatrend_coeff", "label": "AlphaTrend coeff", "type": "number", "step": "0.1", "min": "0.1", "max": "10"},
    {"key": "alphatrend_use_rsi", "label": "Use RSI instead of MFI", "type": "bool"},
    {"key": "ema_filter", "label": "EMA filter", "type": "bool"},
    {"key": "ema_period", "label": "EMA period", "type": "number", "step": "1", "min": "2", "max": "1000"},
    {"key": "volume_filter", "label": "Volume filter", "type": "bool"},
    {"key": "volume_sma_period", "label": "Volume SMA", "type": "number", "step": "1", "min": "2", "max": "500"},
    {"key": "volume_multiplier", "label": "Volume × SMA", "type": "number", "step": "0.1", "min": "0.1", "max": "10"},
    {"key": "fallback_usd_per_gbp", "label": "Fallback USD per GBP", "type": "number", "step": "0.01", "min": "0.5", "max": "3"},
    {"key": "status_minutes", "label": "Phone status every (minutes)", "type": "number", "step": "1", "min": "0", "max": "1440", "help": "0 is off. 60 is hourly. Needs Telegram or ntfy."},
    {"key": "lan_mode", "label": "LAN / iPhone access", "type": "bool", "help": "Needs a restart and DASHBOARD_PIN. Never expose this to the internet."},
    {"key": "port", "label": "Port", "type": "number", "step": "1", "min": "1024", "max": "65535", "help": "Takes effect after a restart."},
]


def create_app(settings: Settings, store: Store, *, background: bool = True) -> FastAPI:
    notifier = Notifier(settings)
    engine = Engine(settings, store, notifier)
    gate = Gate(settings.dashboard_pin, settings.lan_mode)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if background:
            import asyncio

            task = asyncio.create_task(engine.run())
        yield
        await engine.shutdown()
        if task is not None:
            task.cancel()
            import asyncio

            await asyncio.gather(task, return_exceptions=True)
        store.close()

    app = FastAPI(title="SOL Desk", lifespan=lifespan)
    app.state.engine = engine
    app.state.gate = gate
    app.state.settings = settings

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method in WRITE_METHODS:
            site = request.headers.get("sec-fetch-site")
            if site is not None and site not in {"same-origin", "none"}:
                return JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)
        path = request.url.path
        if gate.required and path.startswith("/api/") and path not in PUBLIC_API:
            token = request.cookies.get("sol_desk_session")
            if not gate.valid(token):
                return JSONResponse({"detail": "Sign in required."}, status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; "
            "img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'self'"
        )
        return response

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/")
    async def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js")
    async def service_worker():
        return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript")

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.get("/api/auth/status")
    async def auth_status(request: Request):
        token = request.cookies.get("sol_desk_session")
        return {"required": gate.required, "ok": (not gate.required) or gate.valid(token)}

    @app.post("/api/auth/login")
    async def login(request: Request):
        if not gate.required:
            return {"ok": True, "required": False}
        body = await request.json()
        ip = request.client.host if request.client else "local"
        token = gate.login(str(body.get("pin") or ""), ip)
        if not token:
            return JSONResponse({"detail": "That PIN is not right."}, status_code=401)
        response = JSONResponse({"ok": True})
        response.set_cookie(
            "sol_desk_session",
            token,
            httponly=True,
            samesite="lax",
            max_age=12 * 3600,
            path="/",
        )
        return response

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        gate.drop(request.cookies.get("sol_desk_session"))
        response = JSONResponse({"ok": True})
        response.delete_cookie("sol_desk_session", path="/")
        return response

    @app.get("/api/status")
    async def status():
        return await engine.snapshot()

    @app.get("/api/trades")
    async def trades():
        return {"trades": engine.store.list_trades(engine.settings.mode, limit=200)}

    @app.get("/api/equity")
    async def equity():
        return {"points": engine.store.equity(engine.settings.mode, limit=1500)}

    @app.get("/api/candles")
    async def candles():
        return await engine.candle_payload()

    @app.get("/api/config")
    async def get_config():
        values = engine.settings.public_dict()
        # Selects are strings in the form. Keep numbers as numbers.
        values["max_open_positions"] = str(values["max_open_positions"])
        return {"values": values, "fields": FIELDS}

    @app.post("/api/config")
    async def save_config(request: Request):
        body = await request.json()
        values = body.get("values") if isinstance(body, dict) and "values" in body else body
        if not isinstance(values, dict):
            return JSONResponse({"detail": "Expected a JSON object of settings."}, status_code=400)
        current = engine.settings
        cleaned = dict(values)
        if "max_open_positions" in cleaned:
            cleaned["max_open_positions"] = int(cleaned["max_open_positions"])
        for key, value in list(cleaned.items()):
            if isinstance(value, str) and key not in {"mode", "timeframe", "market_data", "paper_rest_host", "stop_mode", "target_mode"}:
                if value.lower() in {"true", "false"}:
                    cleaned[key] = value.lower() == "true"
        try:
            updated = settings_from_public(cleaned, current)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        path = Path(body.get("path")) if isinstance(body, dict) and body.get("path") else None
        # Ignore a client-supplied path. Always write the project config.
        del path
        save_settings(updated)
        gate.required = updated.lan_mode
        gate.pin = updated.dashboard_pin
        await engine.update_settings(updated)
        log.info("config saved")
        return {"ok": True, "values": updated.public_dict()}

    @app.post("/api/bot/start")
    async def bot_start():
        error = await engine.start()
        if error:
            return JSONResponse({"detail": error}, status_code=400)
        return {"ok": True}

    @app.post("/api/bot/stop")
    async def bot_stop():
        await engine.stop()
        return {"ok": True}

    @app.post("/api/position/close")
    async def close_position():
        error = await engine.close_now()
        if error:
            return JSONResponse({"detail": error}, status_code=409)
        return {"ok": True}

    return app
