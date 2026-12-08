"""Local addresses and the startup banner."""

from __future__ import annotations

import ipaddress
import socket

from bot.config import Settings


def private_ipv4s() -> list[str]:
    found: set[str] = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.3)
        probe.connect(("1.1.1.1", 80))
        found.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    kept = []
    for ip in sorted(found):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_private and not addr.is_loopback:
            kept.append(ip)
    return kept


def port_is_free(host: str, port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
    except OSError:
        return False
    finally:
        sock.close()
    return True


def banner(cfg: Settings) -> str:
    host = cfg.bind_host()
    lines = [
        "",
        "SOL Desk",
        f"Mode: {'SIMULATION (no orders leave this computer)' if cfg.mode == 'sim' else 'TESTNET (paper orders only)'}",
        f"Symbol: {cfg.symbol}  Candle: {cfg.timeframe}  Leverage: {cfg.leverage}x",
        f"Market data setting: {cfg.market_data} public prices",
        f"On this computer: http://127.0.0.1:{cfg.port}",
    ]
    if cfg.lan_mode:
        lines.append("LAN mode is ON. A PIN is required. Do not expose this port to the internet.")
        ips = private_ipv4s()
        if ips:
            for ip in ips:
                lines.append(f"On your iPhone (same Wi-Fi): http://{ip}:{cfg.port}")
        else:
            lines.append("Could not detect a LAN address. On the Mac, run: ipconfig getifaddr en0")
        lines.append("The Mac stays awake while the launcher's caffeinate hold is active.")
    else:
        lines.append("Listening on this computer only. Phone access is off.")
    if cfg.telegram_bot_token and cfg.telegram_chat_id:
        lines.append("Telegram alerts: on")
    else:
        lines.append("Telegram alerts: off")
    if cfg.ntfy_topic:
        lines.append("ntfy alerts: on")
    lines.append("Press Start on the dashboard. Nothing is traded until you do.")
    lines.append("")
    return "\n".join(lines)
