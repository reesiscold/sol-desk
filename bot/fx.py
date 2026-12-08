"""GBP per US dollar, from free keyless sources, with a config fallback."""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

ER_API = "https://open.er-api.com/v6/latest/USD"
FRANKFURTER = "https://api.frankfurter.app/latest?from=GBP&to=USD"


@dataclass
class FxQuote:
    usd_per_gbp: float
    source: str
    as_of: float


def parse_er_api(payload: dict) -> float | None:
    if not isinstance(payload, dict) or payload.get("result") not in {None, "success"}:
        return None
    rates = payload.get("rates") or {}
    gbp = rates.get("GBP")
    try:
        gbp_f = float(gbp)
    except (TypeError, ValueError):
        return None
    if gbp_f <= 0:
        return None
    return 1.0 / gbp_f


def parse_frankfurter(payload: dict) -> float | None:
    if not isinstance(payload, dict):
        return None
    rates = payload.get("rates") or {}
    usd = rates.get("USD")
    try:
        usd_f = float(usd)
    except (TypeError, ValueError):
        return None
    if usd_f <= 0:
        return None
    return usd_f


def fetch_gbp_rate(fallback: float, timeout: float = 8.0) -> FxQuote:
    """Try open.er-api.com, then frankfurter.app, then the configured fallback."""
    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "sol-desk"}) as client:
        try:
            response = client.get(ER_API)
            response.raise_for_status()
            rate = parse_er_api(response.json())
            if rate:
                return FxQuote(rate, "open.er-api.com", time.time())
        except (httpx.HTTPError, ValueError):
            pass
        try:
            response = client.get(FRANKFURTER)
            response.raise_for_status()
            rate = parse_frankfurter(response.json())
            if rate:
                return FxQuote(rate, "frankfurter.app", time.time())
        except (httpx.HTTPError, ValueError):
            pass
    return FxQuote(float(fallback), "fallback", time.time())
