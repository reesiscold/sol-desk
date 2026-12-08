"""Dashboard PIN used only when the server is listening on the LAN."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time


class Gate:
    def __init__(self, pin: str, required: bool):
        self.pin = pin
        self.required = required
        self._sessions: dict[str, float] = {}
        self._fails: dict[str, tuple[int, float]] = {}

    def login(self, offered: str, ip: str) -> str | None:
        now = time.time()
        count, locked_until = self._fails.get(ip, (0, 0.0))
        if locked_until > now:
            return None
        if not self._matches(offered):
            count += 1
            lock = now + 60 if count >= 8 else 0.0
            self._fails[ip] = (count, lock)
            return None
        self._fails.pop(ip, None)
        token = secrets.token_urlsafe(32)
        self._sessions[token] = now + 12 * 3600
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        expiry = self._sessions.get(token)
        if not expiry or expiry < time.time():
            self._sessions.pop(token, None)
            return False
        return True

    def drop(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)

    def _matches(self, offered: str) -> bool:
        if not self.pin:
            return False
        left = hashlib.sha256(offered.encode()).digest()
        right = hashlib.sha256(self.pin.encode()).digest()
        return hmac.compare_digest(left, right)
