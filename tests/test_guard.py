import httpx
import pytest

from bot.guard import (
    MainnetTradingBlocked,
    assert_paper_trading_url,
    assert_public_market_request,
    paper_endpoints,
)
from bot.paper import PaperClient


def test_real_money_hosts_are_refused():
    assert_paper_trading_url("https://testnet.binancefuture.com/fapi/v1/order")
    assert_paper_trading_url("https://demo-fapi.binance.com/fapi/v1/order")
    for url in (
        "https://fapi.binance.com/fapi/v1/order",
        "https://api.binance.com/api/v3/order",
        "https://dapi.binance.com/dapi/v1/order",
        "https://testnet.binancefuture.com.evil.com/fapi/v1/order",
    ):
        with pytest.raises(MainnetTradingBlocked):
            assert_paper_trading_url(url)


def test_market_client_cannot_post_orders():
    assert_public_market_request("GET", "https://fapi.binance.com/fapi/v1/klines")
    with pytest.raises(MainnetTradingBlocked):
        assert_public_market_request("POST", "https://fapi.binance.com/fapi/v1/order")
    with pytest.raises(MainnetTradingBlocked):
        assert_public_market_request("GET", "https://fapi.binance.com/fapi/v1/order")


def test_paper_host_list_is_closed():
    with pytest.raises(MainnetTradingBlocked):
        paper_endpoints("fapi.binance.com")
    assert paper_endpoints("testnet.binancefuture.com")["rest"] == "https://testnet.binancefuture.com"


def test_redirect_away_from_the_paper_host_is_refused():
    def handler(request):
        return httpx.Response(301, headers={"location": "https://fapi.binance.com/fapi/v1/order"})

    client = PaperClient(
        "testnet.binancefuture.com",
        "key",
        "secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(MainnetTradingBlocked):
        client.sync_time()
    client.close()
