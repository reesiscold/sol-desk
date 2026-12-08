"""Paths anchored to the project root, not the shell's current directory."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "sol_desk.sqlite"
LOG_PATH = DATA_DIR / "logs" / "bot.log"
WEB_DIR = ROOT / "web"
SITE_DIR = ROOT / "site"
SITE_DATA = SITE_DIR / "data"
BACKTEST_DIR = ROOT / "backtest_results"
