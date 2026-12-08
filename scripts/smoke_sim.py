"""Boot the desk in sim mode and check that the dashboard answers."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = os.environ.get("SMOKE_PORT", "8765")
DB = Path(os.environ.get("SMOKE_DB", "/tmp/sol-desk-smoke.sqlite"))


def get(path: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as response:
        return response.status, response.read()


def main() -> None:
    if DB.exists():
        DB.unlink()
    env = os.environ.copy()
    env["SOL_DESK_PORT"] = PORT
    env["SOL_DESK_DB"] = str(DB)
    env.pop("SOL_DESK_OPEN_BROWSER", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "bot.main"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.time() + 40
        healthy = False
        while time.time() < deadline:
            if proc.poll() is not None:
                raise SystemExit("desk exited early:\n" + (proc.stdout.read() if proc.stdout else ""))
            try:
                status, body = get("/api/health")
                if status == 200 and b'"ok"' in body:
                    healthy = True
                    break
            except Exception:
                time.sleep(0.4)
        if not healthy:
            raise SystemExit("health check timed out")
        status, raw = get("/api/status")
        body = json.loads(raw)
        if body.get("mode") != "sim" or body.get("symbol") != "SOLUSDT" or body.get("timeframe") != "5m":
            raise SystemExit(f"unexpected status: {body}")
        page_status, page = get("/")
        if page_status != 200 or b"SOL Desk" not in page:
            raise SystemExit("dashboard HTML did not load")
        priced = False
        deadline = time.time() + 30
        while time.time() < deadline:
            _, raw = get("/api/status")
            body = json.loads(raw)
            if body.get("price"):
                priced = True
                print(f"live price {body['price']} via {body.get('market_active')} ({body.get('fx', {}).get('source')})")
                break
            time.sleep(1)
        if not priced:
            print("WARN smoke: dashboard is up but no live price arrived within 30s")
            print(body.get("last_error"), body.get("market_note"))
        else:
            print("smoke ok", body.get("mode"), body.get("timeframe"), body.get("market_note"))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
