import json
import math
import subprocess
from pathlib import Path

from bot.config import Settings
from bot.simulate import run_simulation
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def _frame(n=360):
    rows = []
    price = 80.0
    start = 1_767_225_600_000
    for i in range(n):
        price += 0.35 if (i // 25) % 2 == 0 else -0.22
        rows.append(
            {
                "open_time": start + i * 300_000,
                "open": price - 0.15,
                "high": price + 0.55,
                "low": price - 0.45,
                "close": price,
                "volume": 1500 + (i % 7) * 20,
                "close_time": start + (i + 1) * 300_000 - 1,
            }
        )
    return rows


def test_javascript_replay_matches_python():
    rows = _frame()
    cfg = Settings(daily_max_loss_gbp=0, entry_mode="trend_surge", target_mode="off")
    py = run_simulation(pd.DataFrame(rows), cfg, 1.27)
    payload = {
        "candles": rows,
        "usd": 1.27,
        "settings": {
            "timeframe": "5m",
            "margin_per_trade_gbp": cfg.margin_per_trade_gbp,
            "leverage": cfg.leverage,
            "starting_balance_gbp": cfg.starting_balance_gbp,
            "stop_mode": cfg.stop_mode,
            "target_mode": cfg.target_mode,
            "atr_period": cfg.atr_period,
            "stop_atr_mult": cfg.stop_atr_mult,
            "target_atr_mult": cfg.target_atr_mult,
            "cooldown_candles": cfg.cooldown_candles,
            "daily_max_loss_gbp": 0,
            "taker_fee_rate": cfg.taker_fee_rate,
            "slippage_bps": cfg.slippage_bps,
            "entry_mode": "trend_surge",
            "alphatrend_period": cfg.alphatrend_period,
            "alphatrend_coeff": cfg.alphatrend_coeff,
            "alphatrend_use_rsi": cfg.alphatrend_use_rsi,
            "surge_fast": cfg.surge_fast,
            "surge_slow": cfg.surge_slow,
            "surge_slope_bars": cfg.surge_slope_bars,
            "surge_chop_sensitivity": cfg.surge_chop_sensitivity,
            "surge_chop_lookback": cfg.surge_chop_lookback,
            "surge_strength_lookback": cfg.surge_strength_lookback,
            "step_size": 0.01,
            "tick_size": 0.01,
            "min_qty": 0.01,
            "max_qty": 6000,
            "min_notional": 5,
        },
    }
    script = """
const engine = require(%s);
const input = JSON.parse(process.argv[1]);
const result = engine.replay(input.candles, input.settings, input.usd);
process.stdout.write(JSON.stringify({
  n: result.trades.length,
  reasons: result.trades.map(t => t.exit_reason),
  net: result.net_pnl_usdt
}));
""" % json.dumps(str(ROOT / "site" / "engine.js"))
    proc = subprocess.run(
        ["node", "-e", script, json.dumps(payload)],
        check=True,
        capture_output=True,
        text=True,
    )
    js = json.loads(proc.stdout)
    assert js["n"] == len(py.trades)
    assert js["reasons"] == [trade["exit_reason"] for trade in py.trades]
    assert math.isclose(js["net"], py.net_usdt, rel_tol=1e-6, abs_tol=1e-4)
