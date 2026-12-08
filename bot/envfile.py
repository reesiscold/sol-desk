"""Small .env editor that does not print secret values."""

from __future__ import annotations

from bot.paths import ENV_PATH


def upsert_env(key: str, value: str) -> None:
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    found = False
    out: list[str] = []
    prefix = key + "="
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(prefix) or stripped.startswith(key + " ="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        if out and out[-1].strip():
            out.append("")
        out.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
