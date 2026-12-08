"""Load and save config.yaml. Secrets stay in the environment, never in the yaml."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, fields

import yaml
from dotenv import load_dotenv

from bot.guard import PAPER_REST_HOSTS, hostname_of
from bot.paths import CONFIG_PATH, ENV_PATH

TIMEFRAMES = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
}

MODES = ("sim", "testnet")
MARKET_SOURCES = ("mainnet", "testnet")
STOP_MODES = ("atr", "percent")
TARGET_MODES = ("atr", "percent", "off")
ENTRY_MODES = ("trend_surge", "crossover")


@dataclass
class Settings:
    mode: str = "sim"
    symbol: str = "SOLUSDT"
    timeframe: str = "5m"
    market_data: str = "mainnet"
    paper_rest_host: str = "testnet.binancefuture.com"

    starting_balance_gbp: float = 10000.0
    margin_per_trade_gbp: float = 1500.0
    leverage: int = 10
    max_open_positions: int = 1

    stop_mode: str = "atr"
    target_mode: str = "off"
    atr_period: int = 14
    stop_atr_mult: float = 1.8
    target_atr_mult: float = 3.2
    stop_percent: float = 0.8
    target_percent: float = 1.6
    cooldown_candles: int = 3
    daily_max_loss_gbp: float = 300.0
    maintenance_margin_rate: float = 0.005

    taker_fee_rate: float = 0.0005
    slippage_bps: float = 2.0

    allow_shorts: bool = False
    entry_mode: str = "trend_surge"
    alphatrend_period: int = 14
    alphatrend_coeff: float = 1.5
    alphatrend_use_rsi: bool = False
    surge_fast: int = 21
    surge_slow: int = 55
    surge_slope_bars: int = 3
    surge_chop_sensitivity: float = 1.0
    surge_chop_lookback: int = 100
    surge_strength_lookback: int = 200
    ribbon_1: int = 8
    ribbon_2: int = 13
    ribbon_3: int = 21
    ribbon_4: int = 34
    ribbon_5: int = 55
    bot_enabled: bool = True
    ema_filter: bool = False
    ema_period: int = 200
    volume_filter: bool = False
    volume_sma_period: int = 20
    volume_multiplier: float = 1.2

    fallback_usd_per_gbp: float = 1.27
    fx_refresh_seconds: int = 300

    port: int = 8000
    lan_mode: bool = False
    # 0 disables the repeating Telegram/ntfy status. 60 sends one each hour.
    status_minutes: int = 0

    api_key: str = ""
    api_secret: str = ""
    dashboard_pin: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    ntfy_topic: str = ""
    ntfy_server: str = "https://ntfy.sh"

    def timeframe_ms(self) -> int:
        return TIMEFRAMES[self.timeframe]

    def bind_host(self) -> str:
        return "0.0.0.0" if self.lan_mode else "127.0.0.1"

    def public_dict(self) -> dict:
        """Values the dashboard may see. No secrets."""
        skip = {
            "api_key",
            "api_secret",
            "dashboard_pin",
            "telegram_bot_token",
            "telegram_chat_id",
            "ntfy_topic",
            "ntfy_server",
        }
        data = {}
        for item in fields(self):
            if item.name in skip:
                continue
            value = getattr(self, item.name)
            data[item.name] = value
        data["api_key_set"] = bool(self.api_key and self.api_secret)
        data["pin_set"] = bool(self.dashboard_pin)
        data["telegram_set"] = bool(self.telegram_bot_token and self.telegram_chat_id)
        data["ntfy_set"] = bool(self.ntfy_topic)
        return data


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _section(raw: dict, key: str) -> dict:
    value = raw.get(key) or {}
    if not isinstance(value, dict):
        raise ValueError(f"config.yaml section '{key}' must be a mapping.")
    return value


def validate_settings(cfg: Settings) -> None:
    if cfg.mode not in MODES:
        raise ValueError(
            "mode must be 'sim' or 'testnet'. This bot cannot trade real funds."
        )
    if cfg.timeframe not in TIMEFRAMES:
        raise ValueError(
            f"timeframe must be one of: {', '.join(TIMEFRAMES)}."
        )
    if cfg.market_data not in MARKET_SOURCES:
        raise ValueError("market_data must be 'mainnet' or 'testnet'.")
    host = hostname_of(
        cfg.paper_rest_host if "://" in cfg.paper_rest_host else f"https://{cfg.paper_rest_host}"
    )
    if host not in PAPER_REST_HOSTS:
        raise ValueError(
            "paper_rest_host must be testnet.binancefuture.com or demo-fapi.binance.com. "
            "Real-money hosts are refused."
        )
    cfg.paper_rest_host = host
    if cfg.symbol != "SOLUSDT":
        # The desk is built for this contract. A different symbol would need its own
        # filters and chart copy, so we keep the guard narrow on purpose.
        raise ValueError("This desk trades SOLUSDT only.")
    if not (1 <= cfg.leverage <= 20):
        raise ValueError("leverage must be from 1 to 20. The default is 10.")
    if not (1 <= cfg.margin_per_trade_gbp <= 100_000):
        raise ValueError("margin_per_trade_gbp must be between 1 and 100000.")
    if not (100 <= cfg.starting_balance_gbp <= 10_000_000):
        raise ValueError("starting_balance_gbp looks out of range.")
    if cfg.max_open_positions < 0 or cfg.max_open_positions > 1:
        raise ValueError(
            "max_open_positions must be 0 (no new trades) or 1. "
            "This strategy does not pyramid."
        )
    if cfg.stop_mode not in STOP_MODES or cfg.target_mode not in TARGET_MODES:
        raise ValueError("stop_mode must be 'atr' or 'percent'. target_mode must be 'atr', 'percent', or 'off'.")
    if cfg.entry_mode not in ENTRY_MODES:
        raise ValueError("strategy.entry_mode must be 'trend_surge' or 'crossover'.")
    if not (2 <= cfg.surge_fast < cfg.surge_slow <= 400):
        raise ValueError("Trend Surge fast EMA must be shorter than the slow EMA, and both from 2 to 400.")
    if not (1 <= cfg.surge_slope_bars <= 50):
        raise ValueError("Trend Surge slope smoothing must be from 1 to 50.")
    if not (0.05 <= cfg.surge_chop_sensitivity <= 5):
        raise ValueError("Chop sensitivity must be from 0.05 to 5.")
    if not (10 <= cfg.surge_chop_lookback <= 500 and 20 <= cfg.surge_strength_lookback <= 1000):
        raise ValueError("Trend Surge lookbacks are out of range.")
    ribbons = [cfg.ribbon_1, cfg.ribbon_2, cfg.ribbon_3, cfg.ribbon_4, cfg.ribbon_5]
    if any(not (2 <= length <= 400) for length in ribbons):
        raise ValueError("Ribbon EMA lengths must be from 2 to 400.")
    if not (1 <= cfg.atr_period <= 200 and 1 <= cfg.alphatrend_period <= 200):
        raise ValueError("ATR and AlphaTrend periods must be from 1 to 200.")
    if not (0.1 <= cfg.stop_atr_mult <= 20 and 0.1 <= cfg.target_atr_mult <= 20):
        raise ValueError("ATR stop/target multiples must be from 0.1 to 20.")
    if not (0.05 <= cfg.stop_percent <= 20 and 0.05 <= cfg.target_percent <= 50):
        raise ValueError("stop/target percents are out of range.")
    if not (0 <= cfg.cooldown_candles <= 500):
        raise ValueError("cooldown_candles must be from 0 to 500.")
    if cfg.daily_max_loss_gbp < 0 or cfg.daily_max_loss_gbp > 1_000_000:
        raise ValueError("daily_max_loss_gbp must be 0 (off) or a positive GBP amount.")
    if not (0 <= cfg.taker_fee_rate <= 0.01):
        raise ValueError("taker_fee_rate must be from 0 to 0.01 (1%).")
    if not (0 <= cfg.slippage_bps <= 100):
        raise ValueError("slippage_bps must be from 0 to 100.")
    if not (0.5 <= cfg.fallback_usd_per_gbp <= 3):
        raise ValueError("fallback_usd_per_gbp must be between 0.5 and 3.")
    if not (30 <= cfg.fx_refresh_seconds <= 86_400):
        raise ValueError("fx_refresh_seconds must be from 30 to 86400.")
    if not (1024 <= cfg.port <= 65535):
        raise ValueError("port must be from 1024 to 65535.")
    if not (0 <= cfg.maintenance_margin_rate < 0.2):
        raise ValueError("maintenance_margin_rate must be from 0 up to 0.2.")
    if not (0.1 <= cfg.alphatrend_coeff <= 10):
        raise ValueError("alphatrend_coeff must be from 0.1 to 10.")
    if not (2 <= cfg.ema_period <= 1000 and 2 <= cfg.volume_sma_period <= 500):
        raise ValueError("EMA or volume period is out of range.")
    if not (0.1 <= cfg.volume_multiplier <= 10):
        raise ValueError("volume_multiplier must be from 0.1 to 10.")
    if cfg.lan_mode and len(cfg.dashboard_pin) < 4:
        raise ValueError(
            "LAN mode is on, but DASHBOARD_PIN is missing or shorter than 4 characters. "
            "Put a PIN in .env, or set server.lan_mode back to false."
        )
    if not (0 <= cfg.status_minutes <= 24 * 60):
        raise ValueError("notify.status_minutes must be from 0 (off) to 1440.")
    if cfg.ntfy_server:
        if not cfg.ntfy_server.startswith("https://"):
            raise ValueError("NTFY_SERVER must start with https://")
        if not hostname_of(cfg.ntfy_server):
            raise ValueError("NTFY_SERVER must be an https URL such as https://ntfy.sh.")
    if cfg.ntfy_topic and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", cfg.ntfy_topic):
        raise ValueError(
            "NTFY_TOPIC must be 8–64 characters of letters, numbers, _ or -. "
            "Pick a long random name so strangers cannot guess it."
        )


def _build(
    raw: dict,
    api_key: str,
    api_secret: str,
    pin: str,
    telegram_bot_token: str = "",
    telegram_chat_id: str = "",
    ntfy_topic: str = "",
    ntfy_server: str = "https://ntfy.sh",
) -> Settings:
    account = _section(raw, "account")
    risk = _section(raw, "risk")
    costs = _section(raw, "costs")
    strategy = _section(raw, "strategy")
    alpha = strategy.get("alphatrend") or {}
    ema = strategy.get("ema_filter") or {}
    volume = strategy.get("volume_filter") or {}
    surge = strategy.get("trend_surge") or {}
    ribbon = (surge.get("ribbon") or {}) if isinstance(surge, dict) else {}
    fx = _section(raw, "fx")
    server = _section(raw, "server")
    notify = _section(raw, "notify")
    if not isinstance(alpha, dict) or not isinstance(ema, dict) or not isinstance(volume, dict):
        raise ValueError("strategy filter sections must be mappings.")
    if not isinstance(surge, dict) or not isinstance(ribbon, dict):
        raise ValueError("trend_surge must be a mapping.")

    # A host of 0.0.0.0 is LAN mode even if the flag was left false, so the PIN gate cannot be skipped.
    lan_flag = _as_bool(server.get("lan_mode"), False)
    host_text = str(server.get("host") or "").strip()
    if host_text in {"0.0.0.0", "::"}:
        lan_flag = True

    cfg = Settings(
        mode=str(raw.get("mode", "sim")).strip().lower(),
        symbol=str(raw.get("symbol", "SOLUSDT")).strip().upper(),
        timeframe=str(raw.get("timeframe", "5m")).strip(),
        market_data=str(raw.get("market_data", "mainnet")).strip().lower(),
        paper_rest_host=str(raw.get("paper_rest_host", "testnet.binancefuture.com")).strip(),
        starting_balance_gbp=float(account.get("starting_balance_gbp", 10000)),
        margin_per_trade_gbp=float(account.get("margin_per_trade_gbp", 1500)),
        leverage=int(account.get("leverage", 10)),
        max_open_positions=int(account.get("max_open_positions", 1)),
        stop_mode=str(risk.get("stop_mode", "atr")).strip().lower(),
        target_mode=("off" if risk.get("target_mode", "off") is False else str(risk.get("target_mode", "off")).strip().lower()),
        atr_period=int(risk.get("atr_period", 14)),
        stop_atr_mult=float(risk.get("stop_atr_mult", 1.8)),
        target_atr_mult=float(risk.get("target_atr_mult", 3.2)),
        stop_percent=float(risk.get("stop_percent", 0.8)),
        target_percent=float(risk.get("target_percent", 1.6)),
        cooldown_candles=int(risk.get("cooldown_candles", 3)),
        daily_max_loss_gbp=float(risk.get("daily_max_loss_gbp", 300)),
        maintenance_margin_rate=float(risk.get("maintenance_margin_rate", 0.005)),
        taker_fee_rate=float(costs.get("taker_fee_rate", 0.0005)),
        slippage_bps=float(costs.get("slippage_bps", 2.0)),
        allow_shorts=_as_bool(strategy.get("allow_shorts"), False),
        entry_mode=str(strategy.get("entry_mode", "trend_surge")).strip().lower(),
        alphatrend_period=int(alpha.get("period", 14)),
        alphatrend_coeff=float(alpha.get("coeff", 1.5)),
        alphatrend_use_rsi=_as_bool(alpha.get("use_rsi"), False),
        surge_fast=int(surge.get("fast", 21)),
        surge_slow=int(surge.get("slow", 55)),
        surge_slope_bars=int(surge.get("slope_bars", 3)),
        surge_chop_sensitivity=float(surge.get("chop_sensitivity", 1.0)),
        surge_chop_lookback=int(surge.get("chop_lookback", 100)),
        surge_strength_lookback=int(surge.get("strength_lookback", 200)),
        ribbon_1=int(ribbon.get("ema1", 8)),
        ribbon_2=int(ribbon.get("ema2", 13)),
        ribbon_3=int(ribbon.get("ema3", 21)),
        ribbon_4=int(ribbon.get("ema4", 34)),
        ribbon_5=int(ribbon.get("ema5", 55)),
        bot_enabled=_as_bool(raw.get("bot_enabled"), True),
        ema_filter=_as_bool(ema.get("enabled"), False),
        ema_period=int(ema.get("period", 200)),
        volume_filter=_as_bool(volume.get("enabled"), False),
        volume_sma_period=int(volume.get("sma_period", 20)),
        volume_multiplier=float(volume.get("multiplier", 1.2)),
        fallback_usd_per_gbp=float(fx.get("fallback_usd_per_gbp", 1.27)),
        fx_refresh_seconds=int(fx.get("refresh_seconds", 300)),
        port=int(server.get("port", 8000)),
        lan_mode=lan_flag,
        status_minutes=int(notify.get("status_minutes", 0)),
        api_key=api_key.strip(),
        api_secret=api_secret.strip(),
        dashboard_pin=pin.strip(),
        telegram_bot_token=telegram_bot_token.strip(),
        telegram_chat_id=str(telegram_chat_id).strip(),
        ntfy_topic=ntfy_topic.strip(),
        ntfy_server=(ntfy_server or "https://ntfy.sh").strip().rstrip("/"),
    )
    validate_settings(cfg)
    return cfg


def load_settings(path=None) -> Settings:
    load_dotenv(ENV_PATH, override=False)
    cfg_path = path or CONFIG_PATH
    raw = {}
    if cfg_path.exists():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError("config.yaml must be a mapping at the top level.")
        raw = loaded
    api_key = os.environ.get("BINANCE_API_KEY", "")
    api_secret = os.environ.get("BINANCE_API_SECRET", "")
    pin = os.environ.get("DASHBOARD_PIN", "")
    return _build(
        raw,
        api_key,
        api_secret,
        pin,
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        ntfy_topic=os.environ.get("NTFY_TOPIC", ""),
        ntfy_server=os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
    )


def settings_from_public(values: dict, current: Settings) -> Settings:
    """Merge a dashboard payload onto the current settings. Secrets are kept."""
    merged = current.public_dict()
    merged.update(values or {})
    raw = _raw_from_flat(merged)
    return _build(
        raw,
        current.api_key,
        current.api_secret,
        current.dashboard_pin,
        telegram_bot_token=current.telegram_bot_token,
        telegram_chat_id=current.telegram_chat_id,
        ntfy_topic=current.ntfy_topic,
        ntfy_server=current.ntfy_server,
    )


def _raw_from_flat(flat: dict) -> dict:
    return {
        "bot_enabled": flat.get("bot_enabled", True),
        "mode": flat.get("mode", "sim"),
        "symbol": flat.get("symbol", "SOLUSDT"),
        "timeframe": flat.get("timeframe", "5m"),
        "market_data": flat.get("market_data", "mainnet"),
        "paper_rest_host": flat.get("paper_rest_host", "testnet.binancefuture.com"),
        "account": {
            "starting_balance_gbp": flat.get("starting_balance_gbp", 10000),
            "margin_per_trade_gbp": flat.get("margin_per_trade_gbp", 1500),
            "leverage": flat.get("leverage", 10),
            "max_open_positions": flat.get("max_open_positions", 1),
        },
        "risk": {
            "stop_mode": flat.get("stop_mode", "atr"),
            "target_mode": flat.get("target_mode", "off"),
            "atr_period": flat.get("atr_period", 14),
            "stop_atr_mult": flat.get("stop_atr_mult", 1.8),
            "target_atr_mult": flat.get("target_atr_mult", 3.2),
            "stop_percent": flat.get("stop_percent", 0.8),
            "target_percent": flat.get("target_percent", 1.6),
            "cooldown_candles": flat.get("cooldown_candles", 3),
            "daily_max_loss_gbp": flat.get("daily_max_loss_gbp", 300),
            "maintenance_margin_rate": flat.get("maintenance_margin_rate", 0.005),
        },
        "costs": {
            "taker_fee_rate": flat.get("taker_fee_rate", 0.0005),
            "slippage_bps": flat.get("slippage_bps", 2),
        },
        "strategy": {
            "entry_mode": flat.get("entry_mode", "trend_surge"),
            "allow_shorts": flat.get("allow_shorts", False),
            "alphatrend": {
                "period": flat.get("alphatrend_period", 14),
                "coeff": flat.get("alphatrend_coeff", 1.5),
                "use_rsi": flat.get("alphatrend_use_rsi", False),
            },
            "trend_surge": {
                "fast": flat.get("surge_fast", 21),
                "slow": flat.get("surge_slow", 55),
                "slope_bars": flat.get("surge_slope_bars", 3),
                "chop_sensitivity": flat.get("surge_chop_sensitivity", 1.0),
                "chop_lookback": flat.get("surge_chop_lookback", 100),
                "strength_lookback": flat.get("surge_strength_lookback", 200),
                "ribbon": {
                    "ema1": flat.get("ribbon_1", 8),
                    "ema2": flat.get("ribbon_2", 13),
                    "ema3": flat.get("ribbon_3", 21),
                    "ema4": flat.get("ribbon_4", 34),
                    "ema5": flat.get("ribbon_5", 55),
                },
            },
            "ema_filter": {
                "enabled": flat.get("ema_filter", False),
                "period": flat.get("ema_period", 200),
            },
            "volume_filter": {
                "enabled": flat.get("volume_filter", False),
                "sma_period": flat.get("volume_sma_period", 20),
                "multiplier": flat.get("volume_multiplier", 1.2),
            },
        },
        "fx": {
            "fallback_usd_per_gbp": flat.get("fallback_usd_per_gbp", 1.27),
            "refresh_seconds": flat.get("fx_refresh_seconds", 300),
        },
        "server": {
            "port": flat.get("port", 8000),
            "lan_mode": flat.get("lan_mode", False),
        },
        "notify": {
            "status_minutes": flat.get("status_minutes", 0),
        },
    }


def dump_settings(cfg: Settings) -> str:
    """Rewrite config.yaml with the comments a first-time user needs."""
    shorts = "true" if cfg.allow_shorts else "false"
    use_rsi = "true" if cfg.alphatrend_use_rsi else "false"
    ema_on = "true" if cfg.ema_filter else "false"
    vol_on = "true" if cfg.volume_filter else "false"
    lan = "true" if cfg.lan_mode else "false"
    return f"""# SOL Desk configuration.
# mode: sim needs no account. testnet sends paper orders only.
# Real-money trading is not a mode this file can turn on.
# Cloud tick reads this. A GitHub Actions variable named BOT_ENABLED overrides it when set.
bot_enabled: {"true" if cfg.bot_enabled else "false"}
mode: {cfg.mode}
symbol: {cfg.symbol}

# Candle size the signal is judged on. Closed candles only. Default is 5 minutes.
timeframe: {cfg.timeframe}

# Where live prices come from.
# mainnet = public Binance USD-M prices (real market, read-only, no key).
# testnet = paper-exchange prices, which can differ from the real market.
# Orders never follow this setting. Orders only go to the paper host below.
market_data: {cfg.market_data}

# Paper order host. Allowed: testnet.binancefuture.com or demo-fapi.binance.com.
# fapi.binance.com is the real exchange and is refused in code.
paper_rest_host: {cfg.paper_rest_host}

account:
  # Paper wallet the equity curve starts from. This is not the margin of one trade.
  starting_balance_gbp: {cfg.starting_balance_gbp}
  # Cash set aside for one trade, in pounds, then converted to USDT.
  margin_per_trade_gbp: {cfg.margin_per_trade_gbp}
  # 10x leverage means the position notional is about 10 times the margin.
  leverage: {cfg.leverage}
  # 1 keeps a single position. 0 blocks new entries. This strategy does not scale in.
  max_open_positions: {cfg.max_open_positions}

risk:
  # atr follows volatility. percent is a fixed percent of price (0.8 means 0.8%).
  # target_mode off means AlphaTrend's sell is the exit. The ATR stop stays on as a safety net.
  stop_mode: {cfg.stop_mode}
  target_mode: "{cfg.target_mode}"
  atr_period: {cfg.atr_period}
  stop_atr_mult: {cfg.stop_atr_mult}
  target_atr_mult: {cfg.target_atr_mult}
  stop_percent: {cfg.stop_percent}
  target_percent: {cfg.target_percent}
  # Closed candles to wait after an exit before the next entry. 3 on a 5m chart is 15 minutes.
  cooldown_candles: {cfg.cooldown_candles}
  # London-day loss that blocks new trades and flattens the open one. 0 turns it off.
  daily_max_loss_gbp: {cfg.daily_max_loss_gbp}
  # Used only by the simulator's approximate isolated-liquidation price.
  maintenance_margin_rate: {cfg.maintenance_margin_rate}

costs:
  # 0.0005 is 0.05% taker fee per fill (Binance USD-M regular taker). Charged on entry and exit.
  taker_fee_rate: {cfg.taker_fee_rate}
  # 2 basis points of adverse slippage each fill (1 bp = 0.01%).
  slippage_bps: {cfg.slippage_bps}

strategy:
  # trend_surge: long when AlphaTrend is green and Trend Surge is bullish.
  # crossover: the older AlphaTrend cross only, kept so a comparison backtest can run.
  entry_mode: {cfg.entry_mode}
  # Shorts stay off. A red AlphaTrend closes a long; it does not open a short.
  allow_shorts: {shorts}
  alphatrend:
    period: {cfg.alphatrend_period}
    # 1.5 is the band multiplier. Green means the line is above its value from two bars ago.
    coeff: {cfg.alphatrend_coeff}
    # false uses Money Flow Index, which is the original AlphaTrend choice. true uses RSI.
    use_rsi: {use_rsi}
  # Reimplementation of GapAlgo Trend Surge's published description. The Pine source is closed.
  trend_surge:
    fast: {cfg.surge_fast}
    slow: {cfg.surge_slow}
    slope_bars: {cfg.surge_slope_bars}
    chop_sensitivity: {cfg.surge_chop_sensitivity}
    chop_lookback: {cfg.surge_chop_lookback}
    strength_lookback: {cfg.surge_strength_lookback}
    ribbon:
      ema1: {cfg.ribbon_1}
      ema2: {cfg.ribbon_2}
      ema3: {cfg.ribbon_3}
      ema4: {cfg.ribbon_4}
      ema5: {cfg.ribbon_5}
  ema_filter:
    enabled: {ema_on}
    period: {cfg.ema_period}
  volume_filter:
    enabled: {vol_on}
    sma_period: {cfg.volume_sma_period}
    multiplier: {cfg.volume_multiplier}

fx:
  # Used only when both free GBP/USD sources fail.
  fallback_usd_per_gbp: {cfg.fallback_usd_per_gbp}
  refresh_seconds: {cfg.fx_refresh_seconds}

server:
  port: {cfg.port}
  # false binds to this computer only (127.0.0.1).
  # true binds to 0.0.0.0 so a phone on the same Wi-Fi can connect.
  # LAN mode requires DASHBOARD_PIN in .env and still must not be exposed to the internet.
  # Do not port-forward this, and do not put it behind a public tunnel.
  lan_mode: {lan}

notify:
  # Repeating phone status, in minutes. 0 is off. 60 is hourly.
  # Telegram and ntfy credentials live in .env, not here.
  status_minutes: {cfg.status_minutes}
"""


def save_settings(cfg: Settings, path=None) -> None:
    target = path or CONFIG_PATH
    target.write_text(dump_settings(cfg), encoding="utf-8")
