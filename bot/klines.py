"""Public SOLUSDT klines. Orders are not requested from here."""

from __future__ import annotations

import io
import time
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx

from bot.guard import assert_public_market_request, public_market_endpoints

VISION = "https://data.binance.vision/data/futures/um/daily/klines"


class MarketBlocked(RuntimeError):
    """Raised when Binance answers 451 or otherwise refuses public data."""


@dataclass(frozen=True)
class Candle:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int


def parse_kline_row(row) -> Candle:
    return Candle(
        open_time=int(row[0]),
        open=float(row[1]),
        high=float(row[2]),
        low=float(row[3]),
        close=float(row[4]),
        volume=float(row[5]),
        close_time=int(row[6]),
    )


def drop_open_candle(candles: list[Candle], now_ms: int | None = None) -> list[Candle]:
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    return [c for c in candles if c.close_time < now_ms]


def fetch_recent(source: str, symbol: str, interval: str, limit: int = 500) -> list[Candle]:
    """Recent klines from mainnet public REST or the paper exchange's public REST."""
    base = public_market_endpoints(source)["rest"]
    url = f"{base}/fapi/v1/klines"
    assert_public_market_request("GET", url)
    params = {"symbol": symbol, "interval": interval, "limit": min(limit, 1500)}
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False, headers={"User-Agent": "sol-desk"}) as client:
            response = client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise MarketBlocked(f"Could not reach {source} market data ({exc.__class__.__name__}).") from exc
    if response.status_code == 451:
        raise MarketBlocked(
            f"{source} market data returned HTTP 451. Binance is blocking this network region."
        )
    if response.is_redirect:
        raise MarketBlocked(f"{source} market data redirected ({response.status_code}). Not following it.")
    if response.status_code != 200:
        raise MarketBlocked(f"{source} market data returned HTTP {response.status_code}.")
    rows = response.json()
    if not isinstance(rows, list):
        raise MarketBlocked("Kline response was not a list.")
    return drop_open_candle([parse_kline_row(row) for row in rows])


def fetch_exchange_filters(source: str, symbol: str) -> dict | None:
    base = public_market_endpoints(source)["rest"]
    url = f"{base}/fapi/v1/exchangeInfo"
    assert_public_market_request("GET", url)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False, headers={"User-Agent": "sol-desk"}) as client:
            response = client.get(url)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    return _filters_from_info(response.json(), symbol)


def _filters_from_info(info: dict, symbol: str) -> dict | None:
    for item in info.get("symbols") or []:
        if item.get("symbol") != symbol:
            continue
        found: dict[str, float] = {}
        for filt in item.get("filters") or []:
            kind = filt.get("filterType")
            if kind == "PRICE_FILTER":
                found["tick_size"] = float(filt["tickSize"])
            elif kind == "LOT_SIZE":
                found.setdefault("step_size", float(filt["stepSize"]))
                found.setdefault("min_qty", float(filt["minQty"]))
                found.setdefault("max_qty", float(filt.get("maxQty") or 1_000_000))
            elif kind == "MARKET_LOT_SIZE":
                found["step_size"] = float(filt["stepSize"])
                found["min_qty"] = float(filt["minQty"])
                found["max_qty"] = float(filt["maxQty"])
            elif kind == "MIN_NOTIONAL":
                found["min_notional"] = float(filt.get("notional") or filt.get("minNotional") or 5)
        found.setdefault("step_size", 0.01)
        found.setdefault("min_qty", 0.01)
        found.setdefault("max_qty", 6000.0)
        found.setdefault("tick_size", 0.01)
        found.setdefault("min_notional", 5.0)
        return found
    return None


def fetch_backtest_klines(symbol: str, interval: str, days: int) -> tuple[list[Candle], str]:
    """Prefer paginated mainnet klines. If that host is blocked, use Binance's public archive."""
    end = int(time.time() * 1000)
    start = end - int(days) * 86_400_000
    try:
        candles = _paginate_fapi(symbol, interval, start, end)
        if len(candles) < 100:
            raise MarketBlocked("Mainnet returned too few candles.")
        return candles, "https://fapi.binance.com/fapi/v1/klines"
    except MarketBlocked as first_error:
        candles = _vision_days(symbol, interval, days)
        if len(candles) < 100:
            raise MarketBlocked(
                f"Mainnet klines failed ({first_error}). The public archive also returned too little data."
            ) from first_error
        note = (
            "https://data.binance.vision/data/futures/um/daily/klines "
            f"(fapi.binance.com was not usable: {first_error})"
        )
        return candles, note


def _paginate_fapi(symbol: str, interval: str, start: int, end: int) -> list[Candle]:
    url = "https://fapi.binance.com/fapi/v1/klines"
    assert_public_market_request("GET", url)
    out: list[Candle] = []
    cursor = start
    with httpx.Client(timeout=20.0, follow_redirects=False, headers={"User-Agent": "sol-desk"}) as client:
        while cursor < end:
            response = client.get(
                url,
                params={
                    "symbol": symbol,
                    "interval": interval,
                    "startTime": cursor,
                    "endTime": end,
                    "limit": 1500,
                },
            )
            if response.status_code == 451:
                raise MarketBlocked("HTTP 451 from fapi.binance.com (region block).")
            if response.is_redirect:
                raise MarketBlocked("fapi.binance.com redirected. Not following it.")
            if response.status_code != 200:
                raise MarketBlocked(f"fapi.binance.com returned HTTP {response.status_code}.")
            rows = response.json()
            if not rows:
                break
            batch = [parse_kline_row(row) for row in rows]
            out.extend(batch)
            next_cursor = batch[-1].open_time + 1
            if next_cursor <= cursor or len(rows) < 1500:
                break
            cursor = next_cursor
            time.sleep(0.15)
    # Unique, ordered, drop the candle that is still forming.
    by_open = {c.open_time: c for c in out}
    closed = drop_open_candle(list(by_open.values()))
    closed.sort(key=lambda c: c.open_time)
    return closed


def _vision_days(symbol: str, interval: str, days: int) -> list[Candle]:
    end_day = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_day = end_day - timedelta(days=days - 1)
    candles: list[Candle] = []
    day = start_day
    with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "sol-desk"}) as client:
        while day <= end_day:
            added = _one_vision_day(client, symbol, interval, day)
            candles.extend(added)
            day += timedelta(days=1)
            time.sleep(0.05)
    by_open = {c.open_time: c for c in candles}
    ordered = [by_open[k] for k in sorted(by_open)]
    return ordered


def _one_vision_day(client: httpx.Client, symbol: str, interval: str, day: date) -> list[Candle]:
    name = f"{symbol}-{interval}-{day.isoformat()}.zip"
    url = f"{VISION}/{symbol}/{interval}/{name}"
    response = client.get(url)
    if response.status_code == 404:
        return []
    if response.status_code != 200:
        raise MarketBlocked(f"data.binance.vision returned HTTP {response.status_code} for {name}.")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        members = [n for n in archive.namelist() if n.endswith(".csv") and ".." not in n]
        if not members:
            raise MarketBlocked(f"{name} did not contain a csv.")
        text = archive.read(members[0]).decode("utf-8")
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("open_time"):
            continue
        parts = line.split(",")
        rows.append(parse_kline_row(parts))
    return rows
