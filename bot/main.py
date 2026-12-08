"""Start the desk. `python -m bot` and `python -m bot.main` both land here."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import uvicorn

from bot.config import load_settings
from bot.logging_setup import setup_logging
from bot.netutil import banner, port_is_free
from bot.paths import DB_PATH
from bot.server import create_app
from bot.storage import Store


def _open_browser_later(port: int) -> None:
    def _open() -> None:
        time.sleep(1.3)
        url = f"http://127.0.0.1:{port}/"
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", url])
            elif sys.platform.startswith("linux"):
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    threading.Thread(target=_open, daemon=True).start()


def main() -> None:
    if sys.version_info < (3, 11):
        raise SystemExit(
            f"Python 3.11 or 3.12 is required. This launcher found {sys.version.split()[0]}. "
            "On a Mac, install it from https://www.python.org/downloads/macos/ "
            "or with Homebrew: brew install python@3.12"
        )
    setup_logging()
    try:
        settings = load_settings()
    except ValueError as exc:
        raise SystemExit(f"Configuration problem: {exc}") from exc
    port_env = os.environ.get("SOL_DESK_PORT")
    if port_env:
        settings.port = int(port_env)
    db_path = os.environ.get("SOL_DESK_DB")
    store = Store(DB_PATH if not db_path else __import__("pathlib").Path(db_path))
    host = settings.bind_host()
    if not port_is_free(host, settings.port):
        raise SystemExit(
            f"Port {settings.port} is already in use. Stop the other program, "
            "or change server.port in config.yaml and start again."
        )
    print(banner(settings), flush=True)
    if os.environ.get("SOL_DESK_OPEN_BROWSER") == "1":
        _open_browser_later(settings.port)
    app = create_app(settings, store, background=True)
    uvicorn.run(app, host=host, port=settings.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
