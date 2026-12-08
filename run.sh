#!/bin/bash
# Mac and Linux launcher. On a Mac this also keeps the computer awake.
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${SOL_DESK_CAFFEINATED:-}" ] && command -v caffeinate >/dev/null 2>&1; then
  export SOL_DESK_CAFFEINATED=1
  exec caffeinate -dimsu /bin/bash "$0" "$@"
fi

pick_python() {
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY="$(pick_python)"; then
  echo "Python 3.11 or 3.12 was not found."
  echo "On a Mac, install it from https://www.python.org/downloads/macos/ (the Apple Silicon build)"
  echo "or with Homebrew: brew install python@3.12"
  exit 1
fi

echo "Using $($PY -c 'import sys, platform; print(sys.version.split()[0], platform.machine())')"

if [ -d .venv ]; then
  if ! .venv/bin/python -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    echo "Replacing .venv because it was not made with Python 3.11+."
    rm -rf .venv
  fi
fi
if [ ! -d .venv ]; then
  "$PY" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example. Simulation mode needs nothing filled in."
fi

export SOL_DESK_OPEN_BROWSER=1
if [ -n "${SOL_DESK_CAFFEINATED:-}" ]; then
  echo "This Mac will stay awake until you close this window."
fi
echo "The dashboard will open at http://127.0.0.1:8000 unless you changed the port."
exec python -m bot.main
