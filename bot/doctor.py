"""Self-check for a new machine.

    python -m bot.doctor

Prints PASS, WARN, or FAIL for each check. The process exits 1 when something
the desk cannot run without has failed. A region block on mainnet prices is a
warning when the paper exchange is still reachable.
"""

from __future__ import annotations

import importlib
import platform
import socket
import sys

import httpx

from bot.config import load_settings
from bot.fx import fetch_gbp_rate
from bot.netutil import port_is_free


def check_python() -> tuple[str, str]:
    version = sys.version_info
    arch = platform.machine()
    system = platform.system()
    detail = f"{version.major}.{version.minor}.{version.micro} on {system} {arch}"
    if version < (3, 11):
        return "FAIL", detail + " — install Python 3.11 or 3.12"
    if version[:2] not in {(3, 11), (3, 12)}:
        return "WARN", detail + " — pinned wheels are tested for 3.11 and 3.12"
    if system == "Darwin" and arch not in {"arm64", "aarch64"}:
        return "WARN", detail + " — this Mac is not Apple Silicon"
    return "PASS", detail


def check_imports() -> tuple[str, str]:
    needed = [
        "fastapi",
        "uvicorn",
        "httpx",
        "websockets",
        "pandas",
        "numpy",
        "yaml",
        "dotenv",
        "matplotlib",
        "PIL",
    ]
    missing = []
    for name in needed:
        try:
            importlib.import_module(name)
        except Exception as exc:
            missing.append(f"{name} ({exc.__class__.__name__})")
    if missing:
        return "FAIL", "missing " + ", ".join(missing)
    return "PASS", "fastapi, uvicorn, httpx, websockets, pandas, numpy, pyyaml, matplotlib"


def check_config() -> tuple[str, str]:
    try:
        cfg = load_settings()
    except Exception as exc:
        return "FAIL", str(exc)
    bits = [f"mode={cfg.mode}", f"timeframe={cfg.timeframe}", f"lan={'on' if cfg.lan_mode else 'off'}"]
    if cfg.mode == "testnet" and not (cfg.api_key and cfg.api_secret):
        return "WARN", ", ".join(bits) + " — testnet is selected but API keys are empty"
    return "PASS", ", ".join(bits)


def check_env_file() -> tuple[str, str]:
    from bot.paths import ENV_PATH

    if not ENV_PATH.exists():
        return "WARN", ".env is missing. Copy .env.example to .env (sim mode still runs)."
    return "PASS", ".env is present (values are not shown)"


def check_port() -> tuple[str, str]:
    try:
        cfg = load_settings()
    except Exception as exc:
        return "FAIL", str(exc)
    host = cfg.bind_host()
    if port_is_free(host, cfg.port):
        return "PASS", f"{host}:{cfg.port} is free"
    return "FAIL", f"port {cfg.port} is already in use"


def _get(url: str, timeout: float = 8.0) -> httpx.Response:
    return httpx.get(url, timeout=timeout, follow_redirects=False, headers={"User-Agent": "sol-desk"})


def check_mainnet() -> tuple[str, str]:
    url = "https://fapi.binance.com/fapi/v1/klines?symbol=SOLUSDT&interval=5m&limit=1"
    try:
        response = _get(url)
    except httpx.HTTPError as exc:
        return "WARN", f"public mainnet prices unreachable ({exc.__class__.__name__})"
    if response.status_code == 451:
        return "WARN", "public mainnet prices returned HTTP 451 (region block). The desk will try testnet prices."
    if response.status_code != 200:
        return "WARN", f"public mainnet prices returned HTTP {response.status_code}"
    return "PASS", "public SOLUSDT 5m kline from fapi.binance.com"


def check_testnet() -> tuple[str, str]:
    try:
        response = _get("https://testnet.binancefuture.com/fapi/v1/ping")
    except httpx.HTTPError as exc:
        return "FAIL", f"paper host unreachable ({exc.__class__.__name__})"
    if response.status_code == 200:
        return "PASS", "testnet.binancefuture.com answered ping"
    return "FAIL", f"paper host returned HTTP {response.status_code}"


def check_archive() -> tuple[str, str]:
    from datetime import datetime, timedelta, timezone

    day = (datetime.now(timezone.utc).date() - timedelta(days=2)).isoformat()
    url = (
        "https://data.binance.vision/data/futures/um/daily/klines/"
        f"SOLUSDT/5m/SOLUSDT-5m-{day}.zip"
    )
    try:
        response = _get(url, timeout=15.0)
    except httpx.HTTPError as exc:
        return "WARN", f"public kline archive unreachable ({exc.__class__.__name__})"
    if response.status_code == 200:
        return "PASS", f"archive file for {day} is reachable"
    return "WARN", f"archive returned HTTP {response.status_code}"


def check_fx() -> tuple[str, str]:
    try:
        cfg = load_settings()
        quote = fetch_gbp_rate(cfg.fallback_usd_per_gbp)
    except Exception as exc:
        return "FAIL", str(exc)
    if quote.source == "fallback":
        return "WARN", f"live GBP rate failed, fallback {quote.usd_per_gbp:.4f} USD per GBP"
    return "PASS", f"1 GBP = {quote.usd_per_gbp:.4f} USD via {quote.source}"


def check_telegram() -> tuple[str, str]:
    try:
        cfg = load_settings()
    except Exception as exc:
        return "FAIL", str(exc)
    if not cfg.telegram_bot_token and not cfg.telegram_chat_id:
        return "PASS", "off (optional). Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to enable."
    if bool(cfg.telegram_bot_token) ^ bool(cfg.telegram_chat_id):
        return "WARN", "set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or leave both empty"
    try:
        response = httpx.get(
            f"https://api.telegram.org/bot{cfg.telegram_bot_token}/getMe",
            timeout=15.0,
        )
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return "WARN", f"could not reach Telegram ({exc.__class__.__name__})"
    if response.status_code == 200 and body.get("ok"):
        name = (body.get("result") or {}).get("username") or "bot"
        return "PASS", f"token works for @{name}; chat id is set"
    return "WARN", "Telegram rejected the token"


def check_ntfy() -> tuple[str, str]:
    try:
        cfg = load_settings()
    except Exception as exc:
        return "FAIL", str(exc)
    if not cfg.ntfy_topic:
        return "PASS", "off (optional)"
    url = f"{cfg.ntfy_server}/{cfg.ntfy_topic}"
    try:
        # A GET does not publish a notification. It only checks the host answers.
        response = httpx.get(cfg.ntfy_server, timeout=12.0, follow_redirects=True)
    except httpx.HTTPError as exc:
        return "WARN", f"ntfy host unreachable ({exc.__class__.__name__})"
    if response.status_code < 500:
        return "PASS", f"topic configured, {cfg.ntfy_server} answered HTTP {response.status_code}"
    return "WARN", f"{url} returned HTTP {response.status_code}"


CHECKS = [
    ("Python", check_python),
    ("Packages", check_imports),
    ("config.yaml", check_config),
    (".env", check_env_file),
    ("Port", check_port),
    ("Mainnet prices", check_mainnet),
    ("Paper exchange", check_testnet),
    ("Kline archive", check_archive),
    ("GBP rate", check_fx),
    ("Telegram", check_telegram),
    ("ntfy", check_ntfy),
]


def main() -> None:
    print("SOL Desk doctor")
    print(f"Machine: {platform.system()} {platform.release()} {platform.machine()}")
    failed = False
    for name, fn in CHECKS:
        status, detail = fn()
        print(f"{status:<4}  {name}: {detail}")
        if status == "FAIL":
            failed = True
    if platform.system() != "Darwin":
        print("WARN  Apple Silicon: this doctor is not running on a Mac, so the arm64 launch was not exercised here.")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
