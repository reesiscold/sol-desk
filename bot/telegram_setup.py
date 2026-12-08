"""Find the private chat id for your Telegram bot and write it into .env.

    python -m bot.telegram_setup

Message the bot (press Start) before you run this. The token is read from .env
and is not printed.
"""

from __future__ import annotations

import os
import sys

import httpx
from dotenv import load_dotenv

from bot.envfile import upsert_env
from bot.paths import ENV_PATH


def main() -> None:
    load_dotenv(ENV_PATH, override=False)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN is empty.\n"
            "Create a bot with @BotFather, paste the token into .env, then run this again."
        )
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        response = httpx.get(url, params={"timeout": 0}, timeout=20.0)
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SystemExit(f"Could not reach Telegram ({exc.__class__.__name__}).") from exc
    if response.status_code != 200 or not body.get("ok"):
        desc = body.get("description") if isinstance(body, dict) else response.status_code
        raise SystemExit(f"Telegram rejected the token ({desc}). Check TELEGRAM_BOT_TOKEN in .env.")
    chats: dict[str, str] = {}
    for update in body.get("result") or []:
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            continue
        chat_id = str(chat.get("id"))
        name = " ".join(
            part for part in [chat.get("first_name"), chat.get("last_name"), chat.get("username")] if part
        )
        chats[chat_id] = name or chat_id
    if not chats:
        raise SystemExit(
            "No private chat yet.\n"
            "Open Telegram, find your bot, press Start, send any message, then run this again.\n"
            "Group chats are ignored on purpose."
        )
    print("Private chats that have messaged this bot:")
    for chat_id, name in chats.items():
        print(f"  {chat_id}  {name}")
    chosen = list(chats)[-1]
    if len(chats) > 1:
        print(f"Using the latest one: {chosen} ({chats[chosen]})")
    else:
        print(f"Using {chosen} ({chats[chosen]})")
    upsert_env("TELEGRAM_CHAT_ID", chosen)
    print(f"Wrote TELEGRAM_CHAT_ID into {ENV_PATH.name}. Restart the desk so it picks this up.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as exc:
        if exc.code not in (0, None):
            print(exc, file=sys.stderr)
        raise
