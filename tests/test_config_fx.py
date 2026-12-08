import pytest

from bot.config import Settings, load_settings, save_settings, validate_settings
from bot.fx import parse_er_api, parse_frankfurter
from bot.paths import CONFIG_PATH


def test_shipped_defaults_are_the_five_minute_desk():
    cfg = load_settings(CONFIG_PATH)
    assert cfg.mode == "sim"
    assert cfg.symbol == "SOLUSDT"
    assert cfg.timeframe == "5m"
    assert cfg.alphatrend_coeff == 1.5
    assert cfg.target_mode == "off"
    assert cfg.entry_mode == "trend_surge"
    assert cfg.surge_fast == 21 and cfg.surge_slow == 55
    assert cfg.surge_chop_sensitivity == 1.0
    assert cfg.margin_per_trade_gbp == 1500
    assert cfg.leverage == 10
    assert cfg.cooldown_candles == 3
    assert cfg.stop_atr_mult == 1.8
    assert cfg.target_atr_mult == 3.2
    assert cfg.allow_shorts is False
    assert cfg.lan_mode is False
    assert cfg.taker_fee_rate == 0.0005


def test_live_mode_and_real_host_are_rejected(tmp_path):
    cfg = Settings(mode="live")
    with pytest.raises(ValueError):
        validate_settings(cfg)
    cfg = Settings(paper_rest_host="fapi.binance.com")
    with pytest.raises(ValueError):
        validate_settings(cfg)


def test_config_round_trip(tmp_path):
    cfg = Settings(cooldown_candles=4, timeframe="15m")
    path = tmp_path / "config.yaml"
    save_settings(cfg, path)
    loaded = load_settings(path)
    assert loaded.cooldown_candles == 4
    assert loaded.timeframe == "15m"
    assert loaded.margin_per_trade_gbp == 1500


def test_fx_parsers():
    assert parse_er_api({"result": "success", "rates": {"GBP": 0.8}}) == pytest.approx(1.25)
    assert parse_frankfurter({"rates": {"USD": 1.2986}}) == pytest.approx(1.2986)
    assert parse_er_api({"result": "error"}) is None
    assert parse_frankfurter({}) is None
