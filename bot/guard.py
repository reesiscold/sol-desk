"""Hard stop against real-money Binance trading.

Public market data may be read from the mainnet futures host. Orders, account
calls, and user-data streams may only go to the paper hosts below.
"""

from urllib.parse import urlparse

PAPER_REST_HOSTS = frozenset(
    {
        "testnet.binancefuture.com",
        "demo-fapi.binance.com",
    }
)

# Real-money hosts. A signed request must never be aimed at these.
REAL_MONEY_HOSTS = frozenset(
    {
        "fapi.binance.com",
        "dapi.binance.com",
        "api.binance.com",
        "fstream.binance.com",
        "dstream.binance.com",
        "stream.binance.com",
        "ws-fapi.binance.com",
        "demo.binance.com",  # website only; not an order API
    }
)

PUBLIC_MARKET_PATHS = frozenset(
    {
        "/fapi/v1/klines",
        "/fapi/v1/exchangeInfo",
        "/fapi/v1/ticker/price",
        "/fapi/v1/time",
        "/fapi/v1/premiumIndex",
    }
)


class MainnetTradingBlocked(RuntimeError):
    """Raised when code tries to send an order or signed call off the paper hosts."""


def hostname_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().strip(".")
    return host


def assert_paper_trading_url(url: str) -> None:
    """Allow a trading URL only when its host is a known paper host."""
    host = hostname_of(url)
    if host not in PAPER_REST_HOSTS:
        raise MainnetTradingBlocked(
            "Refusing to send an order or signed account request to "
            f"{host or url!r}. This bot only places orders on Binance Futures "
            "paper trading (testnet.binancefuture.com or demo-fapi.binance.com). "
            "Real-money mainnet trading is disabled."
        )


def assert_public_market_request(method: str, url: str) -> None:
    """Market-data client: GET only, and only the public read paths."""
    if method.upper() != "GET":
        raise MainnetTradingBlocked(
            f"Market data client refuses {method.upper()} {url}. "
            "It cannot place orders."
        )
    path = urlparse(url).path
    if path not in PUBLIC_MARKET_PATHS:
        raise MainnetTradingBlocked(
            f"Market data client refuses path {path}. "
            "It can only read public klines, exchange info, and prices."
        )


def paper_endpoints(host: str) -> dict[str, str]:
    """REST and websocket bases for a paper host. Raises if the host is not paper."""
    cleaned = hostname_of(host if "://" in host else f"https://{host}")
    if cleaned not in PAPER_REST_HOSTS:
        raise MainnetTradingBlocked(
            f"{host!r} is not an allowed paper-trading host. "
            f"Use one of: {', '.join(sorted(PAPER_REST_HOSTS))}."
        )
    if cleaned == "testnet.binancefuture.com":
        return {
            "rest": "https://testnet.binancefuture.com",
            "market_ws": "wss://stream.binancefuture.com",
            "user_ws": "wss://stream.binancefuture.com",
        }
    return {
        "rest": "https://demo-fapi.binance.com",
        "market_ws": "wss://demo-fstream.binance.com",
        "user_ws": "wss://demo-fstream.binance.com",
    }


def public_market_endpoints(source: str) -> dict[str, str]:
    """Public price endpoints. `mainnet` is read-only; `testnet` uses the paper host's public stream."""
    if source == "mainnet":
        return {
            "rest": "https://fapi.binance.com",
            "market_ws": "wss://fstream.binance.com",
        }
    if source == "testnet":
        paper = paper_endpoints("testnet.binancefuture.com")
        return {"rest": paper["rest"], "market_ws": paper["market_ws"]}
    raise ValueError("market_data must be 'mainnet' or 'testnet'.")
