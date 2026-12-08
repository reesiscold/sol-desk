"""Run the live strategy on recent public SOLUSDT 5m futures klines.

    python backtest.py
    python backtest.py --days 30

Tries https://fapi.binance.com/fapi/v1/klines first. If that host is blocked, it
uses Binance's public futures archive at data.binance.vision. It does not invent
results. GBP figures use today's GBP rate for the whole window, not the rate
on each historical day.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from dataclasses import replace

from bot.config import load_settings
from bot.fx import fetch_gbp_rate
from bot.klines import MarketBlocked, fetch_backtest_klines
from bot.paths import BACKTEST_DIR
from bot.simulate import run_simulation


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest the SOL Desk defaults on public 5m klines.")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if args.days < 2 or args.days > 120:
        raise SystemExit("--days must be from 2 to 120.")
    cfg = load_settings()
    print(f"Loading {args.days} days of {cfg.symbol} {cfg.timeframe} futures klines...")
    try:
        candles, source = fetch_backtest_klines(cfg.symbol, cfg.timeframe, args.days)
    except MarketBlocked as exc:
        raise SystemExit(
            "Backtest could not download public klines, so there are no results to report.\n" + str(exc)
        ) from exc
    if len(candles) < 100:
        raise SystemExit(f"Only {len(candles)} candles came back. Not enough to backtest.")
    quote = fetch_gbp_rate(cfg.fallback_usd_per_gbp)
    frame = pd.DataFrame(
        {
            "open_time": [c.open_time for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
            "close_time": [c.close_time for c in candles],
        }
    )
    result = run_simulation(frame, cfg, quote.usd_per_gbp)
    old_cfg = replace(cfg, entry_mode="crossover", alphatrend_coeff=1.0, target_mode="atr")
    old = run_simulation(frame, old_cfg, quote.usd_per_gbp)
    start = datetime.fromtimestamp(candles[0].open_time / 1000, tz=timezone.utc)
    end = datetime.fromtimestamp(candles[-1].close_time / 1000, tz=timezone.utc)
    trades = len(result.trades)
    win_rate = (result.wins / trades) if trades else 0.0
    gbp = result.net_usdt / quote.usd_per_gbp if quote.usd_per_gbp else 0.0
    fees_gbp = result.fees_usdt / quote.usd_per_gbp if quote.usd_per_gbp else 0.0
    factor = "no losing trades" if result.profit_factor is None and result.wins else (
        None if result.profit_factor is None else round(result.profit_factor, 3)
    )
    report = {
        "symbol": cfg.symbol,
        "timeframe": cfg.timeframe,
        "days_requested": args.days,
        "bars": len(candles),
        "from": start.isoformat(),
        "to": end.isoformat(),
        "source": source,
        "usd_per_gbp": quote.usd_per_gbp,
        "fx_source": quote.source,
        "gbp_note": "GBP uses this single rate for the whole window, not the rate on each historical day.",
        "trades": trades,
        "wins": result.wins,
        "losses": result.losses,
        "breakeven": result.breakeven,
        "win_rate": win_rate,
        "net_usdt": result.net_usdt,
        "net_gbp": gbp,
        "max_drawdown_usdt": result.max_drawdown_usdt,
        "max_drawdown_pct": result.max_drawdown_pct,
        "profit_factor_after_fees": factor,
        "fees_usdt": result.fees_usdt,
        "fees_gbp": fees_gbp,
        "slippage_usdt": result.slippage_usdt,
        "starting_usdt": result.starting_usdt,
        "ending_usdt": result.ending_usdt,
        "strategy": "alphatrend_1.5_and_trend_surge",
        "strategy_note": "Trend Surge is a reimplementation of GapAlgo's published description. Take-profit is off. ATR stop stays on.",
        "settings": {
            "margin_per_trade_gbp": cfg.margin_per_trade_gbp,
            "leverage": cfg.leverage,
            "cooldown_candles": cfg.cooldown_candles,
            "alphatrend_coeff": cfg.alphatrend_coeff,
            "entry_mode": cfg.entry_mode,
            "target_mode": cfg.target_mode,
            "stop_atr_mult": cfg.stop_atr_mult,
            "taker_fee_rate": cfg.taker_fee_rate,
            "slippage_bps": cfg.slippage_bps,
            "daily_max_loss_gbp": cfg.daily_max_loss_gbp,
            "allow_shorts": cfg.allow_shorts,
            "surge_fast": cfg.surge_fast,
            "surge_slow": cfg.surge_slow,
            "chop_sensitivity": cfg.surge_chop_sensitivity,
        },
        "previous_alphatrend_only": {
            "note": "Older rules: AlphaTrend coeff 1.0, enter on the buy cross, ATR take-profit 3.2 on.",
            "trades": len(old.trades),
            "wins": old.wins,
            "losses": old.losses,
            "win_rate": (old.wins / len(old.trades)) if old.trades else 0.0,
            "net_usdt": old.net_usdt,
            "net_gbp": old.net_usdt / quote.usd_per_gbp if quote.usd_per_gbp else 0.0,
            "max_drawdown_usdt": old.max_drawdown_usdt,
            "max_drawdown_pct": old.max_drawdown_pct,
            "profit_factor_after_fees": None if old.profit_factor is None else round(old.profit_factor, 3),
            "fees_usdt": old.fees_usdt,
        },
    }
    BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
    (BACKTEST_DIR / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    _write_csv(result.trades, BACKTEST_DIR / "trades.csv")
    _write_html(report, result.equity, BACKTEST_DIR / "equity.html")
    png = _write_png(result.equity, BACKTEST_DIR / "equity.png", report)
    _print(report, png)


def _print(report: dict, png: str | None) -> None:
    factor = report["profit_factor_after_fees"]
    factor_s = "n/a (no completed loss)" if factor is None else str(factor)
    print()
    print("SOL Desk backtest")
    print(f"Source: {report['source']}")
    print(f"Bars: {report['bars']}  {report['from']} → {report['to']}")
    print(f"GBP rate: 1 GBP = {report['usd_per_gbp']:.4f} USD ({report['fx_source']})")
    print(f"Trades: {report['trades']}")
    print(
        f"Win rate: {report['win_rate'] * 100:.1f}% "
        f"({report['wins']} wins, {report['losses']} losses, {report['breakeven']} flat)"
    )
    print(f"Net P&L: {report['net_usdt']:.2f} USDT (£{report['net_gbp']:.2f})")
    print(
        f"Max drawdown: {report['max_drawdown_usdt']:.2f} USDT "
        f"({report['max_drawdown_pct'] * 100:.2f}%)"
    )
    print(f"Profit factor (after fees): {factor_s}")
    print(f"Fees paid: {report['fees_usdt']:.2f} USDT (£{report['fees_gbp']:.2f})")
    prev = report["previous_alphatrend_only"]
    print(
        "Previous AlphaTrend-only (coeff 1.0, take-profit on): "
        f"{prev['trades']} trades, win rate {prev['win_rate'] * 100:.1f}%, "
        f"net {prev['net_usdt']:.2f} USDT (£{prev['net_gbp']:.2f}), "
        f"fees {prev['fees_usdt']:.2f} USDT"
    )
    print(f"Slippage cost: {report['slippage_usdt']:.2f} USDT")
    print(f"Saved: {BACKTEST_DIR / 'report.json'}")
    print(f"Saved: {BACKTEST_DIR / 'equity.html'}")
    if png:
        print(f"Saved: {png}")
    print(report["gbp_note"])


def _write_csv(trades: list[dict], path: Path) -> None:
    if not trades:
        path.write_text("no trades\n", encoding="utf-8")
        return
    columns = [
        "side", "qty", "entry_time", "exit_time", "entry_price", "exit_price",
        "gross_pnl_usdt", "fees_usdt", "slippage_usdt", "net_pnl_usdt", "net_pnl_gbp",
        "exit_reason",
    ]
    lines = [",".join(columns)]
    for trade in trades:
        lines.append(",".join(str(trade.get(col, "")) for col in columns))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_html(report: dict, equity: list[dict], path: Path) -> None:
    xs = [point["ts"] for point in equity]
    ys = [round(point["equity_usdt"], 2) for point in equity]
    width, height = 960, 360
    if ys:
        lo, hi = min(ys), max(ys)
        span = hi - lo or 1
        coords = []
        for i, y in enumerate(ys):
            x = 40 + (width - 60) * (i / max(1, len(ys) - 1))
            py = 20 + (height - 40) * (1 - (y - lo) / span)
            coords.append(f"{x:.1f},{py:.1f}")
        poly = " ".join(coords)
    else:
        poly = ""
        lo = hi = 0
    factor = report["profit_factor_after_fees"]
    html = f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
  <meta charset="utf-8">
  <title>SOL Desk backtest</title>
  <style>
    body {{ font-family: sans-serif; background: #0c1016; color: #e8eef6; margin: 24px; }}
    svg {{ background: #151b24; border-radius: 12px; width: 100%; max-width: 960px; }}
    dt {{ color: #b0bccb; }}
    dl {{ display: grid; grid-template-columns: 220px 1fr; gap: 6px 12px; max-width: 720px; }}
  </style>
</head>
<body>
  <h1>SOL Desk backtest</h1>
  <p>{report["symbol"]} {report["timeframe"]} · {report["from"]} → {report["to"]}</p>
  <svg viewBox="0 0 {width} {height}" role="img" aria-label="Equity curve in USDT">
    <polyline fill="none" stroke="#8eb7ff" stroke-width="2" points="{poly}"/>
  </svg>
  <p>Equity from {lo:.2f} to {hi:.2f} USDT.</p>
  <dl>
    <dt>Trades</dt><dd>{report["trades"]}</dd>
    <dt>Win rate</dt><dd>{report["win_rate"] * 100:.1f}%</dd>
    <dt>Net</dt><dd>{report["net_usdt"]:.2f} USDT (£{report["net_gbp"]:.2f})</dd>
    <dt>Max drawdown</dt><dd>{report["max_drawdown_usdt"]:.2f} USDT ({report["max_drawdown_pct"] * 100:.2f}%)</dd>
    <dt>Profit factor after fees</dt><dd>{factor}</dd>
    <dt>Fees</dt><dd>{report["fees_usdt"]:.2f} USDT (£{report["fees_gbp"]:.2f})</dd>
    <dt>Source</dt><dd>{report["source"]}</dd>
  </dl>
  <p>{report["gbp_note"]}</p>
</body>
</html>
"""
    path.write_text(html, encoding="utf-8")


def _write_png(equity: list[dict], path: Path, report: dict) -> str | None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"PNG skipped ({exc}). The HTML equity curve was still written.")
        return None
    if not equity:
        return None
    times = [datetime.fromtimestamp(point["ts"] / 1000, tz=timezone.utc) for point in equity]
    values = [point["equity_usdt"] for point in equity]
    fig, ax = plt.subplots(figsize=(10, 4.6), dpi=120)
    ax.plot(times, values, color="#1f6feb", linewidth=1.6)
    ax.set_title(
        f"SOL Desk equity · {report['symbol']} {report['timeframe']} · "
        f"net {report['net_usdt']:.2f} USDT"
    )
    ax.set_ylabel("USDT")
    ax.grid(True, alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return str(path)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(0)
