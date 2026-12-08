from fastapi.testclient import TestClient

from bot.auth import Gate
from bot.config import Settings
from bot.engine import _paper_stream
from bot.notify import chat_allowed, normalise_command, status_text
from bot.server import create_app
from bot.storage import Store


def test_commands_and_chat_lock():
    assert normalise_command("/status") == "status"
    assert normalise_command("/PnL@SOLDeskBot now") == "pnl"
    assert normalise_command("hello") == ""
    assert chat_allowed(42, "private", "42")
    assert not chat_allowed(42, "group", "42")
    assert not chat_allowed(7, "private", "42")
    assert not chat_allowed(42, "private", "")


def test_status_text_includes_both_currencies():
    text = status_text(
        {
            "running": True,
            "mode": "sim",
            "timeframe": "5m",
            "price": 60.5,
            "position": None,
            "realised_usdt": 12.5,
            "daily_pnl_gbp": -3.2,
            "win_rate": 0.5,
            "trades": 4,
            "unrealised_usdt": 0,
            "fx": {"usd_per_gbp": 1.25},
        }
    )
    assert "12.50 USDT" in text
    assert "£10.00" in text
    assert "5m" in text


def test_paper_stream_host_lock():
    assert _paper_stream("wss://stream.binancefuture.com/ws/abc")
    assert _paper_stream("wss://demo-fstream.binance.com/ws/abc")
    assert not _paper_stream("wss://fstream.binance.com/ws/abc")
    assert not _paper_stream("wss://ws-fapi.binance.com/ws-fapi/v1")


def test_lan_mode_requires_the_pin(tmp_path):
    settings = Settings(lan_mode=True, dashboard_pin="2468")
    app = create_app(settings, Store(tmp_path / "desk.sqlite"), background=False)
    with TestClient(app) as client:
        assert client.get("/api/status").status_code == 401
        assert client.post("/api/auth/login", json={"pin": "0000"}).status_code == 401
        ok = client.post("/api/auth/login", json={"pin": "2468"})
        assert ok.status_code == 200
        assert client.get("/api/status").status_code == 200
        blocked = client.post(
            "/api/bot/start",
            headers={"sec-fetch-site": "cross-site"},
        )
        assert blocked.status_code == 403


def test_localhost_mode_does_not_ask_for_a_pin(tmp_path):
    settings = Settings(lan_mode=False, dashboard_pin="2468")
    app = create_app(settings, Store(tmp_path / "desk.sqlite"), background=False)
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "SOL Desk" in page.text
        status = client.get("/api/status")
        assert status.status_code == 200
        body = status.json()
        assert body["mode"] == "sim"
        assert body["symbol"] == "SOLUSDT"
        assert body["timeframe"] == "5m"
        started = client.post("/api/bot/start")
        assert started.status_code == 200


def test_pin_compare_does_not_accept_a_blank_guess():
    gate = Gate("2468", True)
    assert gate.login("", "1.2.3.4") is None
    assert gate.login("2468", "1.2.3.4")
