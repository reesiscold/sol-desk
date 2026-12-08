"""Signed client for Binance USD-M paper trading only.

The host is chosen from the paper allow-list. Redirects are not followed, so a
paper host that starts pointing at the real exchange cannot receive the API key.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from urllib.parse import urlencode

import httpx

from bot.guard import MainnetTradingBlocked, assert_paper_trading_url, paper_endpoints
from bot.sizing import format_step

REDIRECTS = {301, 302, 303, 307, 308}
IGNORE_CODES = {-4046, -4059}


class PaperError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class PaperClient:
    def __init__(self, host: str, api_key: str, api_secret: str, transport=None):
        self.endpoints = paper_endpoints(host)
        assert_paper_trading_url(self.endpoints["rest"])
        self.api_key = api_key
        self.api_secret = api_secret
        self.offset_ms = 0
        self._client = httpx.Client(
            timeout=20.0,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": "sol-desk", "X-MBX-APIKEY": api_key},
        )

    def close(self) -> None:
        self._client.close()

    def sync_time(self) -> None:
        payload = self._request("GET", "/fapi/v1/time")
        self.offset_ms = int(payload["serverTime"]) - int(time.time() * 1000)

    def set_leverage(self, symbol: str, leverage: int) -> None:
        self._request(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": symbol, "leverage": leverage},
            signed=True,
        )

    def set_isolated(self, symbol: str) -> None:
        try:
            self._request(
                "POST",
                "/fapi/v1/marginType",
                {"symbol": symbol, "marginType": "ISOLATED"},
                signed=True,
            )
        except PaperError as exc:
            if exc.code not in IGNORE_CODES and "No need to change" not in str(exc):
                raise

    def set_one_way(self) -> None:
        try:
            self._request(
                "POST",
                "/fapi/v1/positionSide/dual",
                {"dualSidePosition": "false"},
                signed=True,
            )
        except PaperError as exc:
            if exc.code not in IGNORE_CODES and "No need to change" not in str(exc):
                raise

    def market(self, symbol: str, side: str, qty: float, step: float, reduce_only: bool = False) -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": format_step(qty, step),
            "newOrderRespType": "RESULT",
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._request("POST", "/fapi/v1/order", params, signed=True)

    def protection(self, symbol: str, exit_side: str, order_type: str, stop_price: float, tick: float, qty: float, step: float) -> None:
        close_params = {
            "symbol": symbol,
            "side": exit_side,
            "type": order_type,
            "stopPrice": format_step(stop_price, tick),
            "closePosition": "true",
            "workingType": "MARK_PRICE",
        }
        try:
            self._request("POST", "/fapi/v1/order", close_params, signed=True)
            return
        except PaperError:
            pass
        reduce_params = {
            "symbol": symbol,
            "side": exit_side,
            "type": order_type,
            "stopPrice": format_step(stop_price, tick),
            "quantity": format_step(qty, step),
            "reduceOnly": "true",
            "workingType": "MARK_PRICE",
        }
        self._request("POST", "/fapi/v1/order", reduce_params, signed=True)

    def cancel_all(self, symbol: str) -> None:
        self._request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, signed=True)

    def position_risk(self, symbol: str) -> list[dict]:
        payload = self._request("GET", "/fapi/v2/positionRisk", {"symbol": symbol}, signed=True)
        return payload if isinstance(payload, list) else []

    def usdt_balance(self) -> float | None:
        payload = self._request("GET", "/fapi/v2/balance", signed=True)
        if not isinstance(payload, list):
            return None
        for row in payload:
            if row.get("asset") == "USDT":
                return float(row.get("balance") or row.get("availableBalance") or 0)
        return None

    def recent_trades(self, symbol: str) -> list[dict]:
        payload = self._request("GET", "/fapi/v1/userTrades", {"symbol": symbol, "limit": 20}, signed=True)
        return payload if isinstance(payload, list) else []

    def listen_key(self) -> str:
        payload = self._request("POST", "/fapi/v1/listenKey")
        return str(payload.get("listenKey") or "")

    def keepalive(self) -> None:
        self._request("PUT", "/fapi/v1/listenKey")

    def _request(self, method: str, path: str, params: dict | None = None, signed: bool = False) -> dict | list:
        url = self.endpoints["rest"] + path
        assert_paper_trading_url(url)
        query = dict(params or {})
        if signed:
            query["timestamp"] = int(time.time() * 1000) + self.offset_ms
            query["recvWindow"] = 10_000
            encoded = urlencode(query)
            signature = hmac.new(
                self.api_secret.encode(),
                encoded.encode(),
                hashlib.sha256,
            ).hexdigest()
            encoded = encoded + "&signature=" + signature
        else:
            encoded = urlencode(query)
        target = url if not encoded else f"{url}?{encoded}"
        response = self._client.request(method, target)
        if response.status_code in REDIRECTS:
            raise MainnetTradingBlocked(
                "The paper host returned a redirect. This bot will not follow it, "
                "because the API key must not be sent to another host."
            )
        if response.status_code >= 400:
            message, code = _error_bits(response)
            raise PaperError(message, code)
        if not response.content:
            return {}
        return response.json()


def _error_bits(response: httpx.Response) -> tuple[str, int | None]:
    try:
        body = response.json()
    except ValueError:
        return f"Paper exchange returned HTTP {response.status_code}.", None
    if isinstance(body, dict):
        code = body.get("code")
        msg = body.get("msg") or f"HTTP {response.status_code}"
        try:
            code_i = int(code) if code is not None else None
        except (TypeError, ValueError):
            code_i = None
        return str(msg), code_i
    return f"Paper exchange returned HTTP {response.status_code}.", None
