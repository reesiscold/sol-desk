const $ = (id) => document.getElementById(id);
const engine = window.SolEngine;
let chart;
let candlesSeries;
let atSeries;
let equityChart;
let theme = localStorage.getItem("sol-theme") || "dark";

function applyTheme() {
  document.documentElement.dataset.theme = theme === "light" ? "light" : "dark";
  $("theme").textContent = theme === "light" ? "Dark" : "Light";
}
applyTheme();
$("theme").onclick = () => {
  theme = theme === "light" ? "dark" : "light";
  localStorage.setItem("sol-theme", theme);
  applyTheme();
};

function money(n) {
  const v = Number(n) || 0;
  const sign = v < 0 ? "−" : "";
  return sign + "£" + Math.abs(v).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function usdt(n) {
  const v = Number(n) || 0;
  const sign = v < 0 ? "−" : "";
  return sign + Math.abs(v).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " USDT";
}
function chip(id, name, state) {
  const el = $(id);
  const word = state === "bullish" ? "green" : state === "bearish" ? "red" : (state || "…");
  el.textContent = name + " · " + word;
  el.className = "chip " + (state === "green" || state === "bullish" ? "green" : state === "red" || state === "bearish" ? "red" : state === "chop" ? "chop" : "");
}
function age(ms) {
  if (!ms) return "no tick yet";
  const mins = Math.round((Date.now() - ms) / 60000);
  if (mins < 1) return "ticked just now";
  if (mins === 1) return "last tick 1 minute ago";
  return "last tick " + mins + " minutes ago";
}

async function loadJson(path) {
  const response = await fetch(path + "?t=" + Date.now());
  if (!response.ok) return null;
  return response.json();
}

async function klines(interval, limit) {
  const url = "https://data-api.binance.vision/api/v3/klines?symbol=SOLUSDT&interval=" + interval + "&limit=" + limit;
  const rows = await fetch(url).then((r) => r.json());
  const now = Date.now();
  return rows.filter((row) => row[6] < now).map((row) => ({
    open_time: row[0], open: +row[1], high: +row[2], low: +row[3], close: +row[4], volume: +row[5], close_time: row[6],
  }));
}

function paintChart(rows, trades) {
  if (typeof LightweightCharts === "undefined") return;
  const box = $("chart");
  if (!chart) {
    chart = LightweightCharts.createChart(box, {
      layout: { background: { color: "transparent" }, textColor: "#aeb8c6" },
      grid: { vertLines: { color: "rgba(127,127,127,0.12)" }, horzLines: { color: "rgba(127,127,127,0.12)" } },
      timeScale: { timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderVisible: false },
    });
    candlesSeries = chart.addCandlestickSeries();
    atSeries = chart.addLineSeries({ color: "#9ec1ff", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    window.__ribbons = [8, 13, 21, 34, 55].map(() => chart.addLineSeries({
      lineWidth: 1, priceLineVisible: false, lastValueVisible: false, color: "#8b97a8",
    }));
    new ResizeObserver(() => {
      const rect = box.getBoundingClientRect();
      chart.applyOptions({ width: rect.width, height: rect.height });
    }).observe(box);
  }
  const prepared = engine.prepare(rows, engine.defaults());
  const colour = { bullish: "#3ecf8e", bearish: "#ff6b7d", chop: "#8b97a8" };
  candlesSeries.setData(prepared.map((row) => {
    const paint = colour[row.surge] || colour.chop;
    return { time: Math.floor(row.open_time / 1000), open: row.open, high: row.high, low: row.low, close: row.close, color: paint, wickColor: paint, borderColor: paint };
  }));
  atSeries.setData(prepared.filter((row) => row.at === row.at).map((row) => ({ time: Math.floor(row.open_time / 1000), value: row.at })));
  window.__ribbons.forEach((series, index) => {
    series.setData(prepared.filter((row) => row.ribbon[index] === row.ribbon[index]).map((row) => ({
      time: Math.floor(row.open_time / 1000), value: row.ribbon[index],
    })));
  });
  const markers = [];
  (trades || []).forEach((trade) => {
    if (!trade.entry_candle_open && !trade.open_time) return;
    const open = trade.entry_candle_open || trade.open_time;
    markers.push({ time: Math.floor(open / 1000), position: "belowBar", color: "#3ecf8e", shape: "arrowUp", text: "Buy" });
    if (trade.exit_time || trade.close_time) {
      const exit = trade.exit_time || trade.close_time;
      const win = Number(trade.net_pnl_usdt) > 0;
      markers.push({ time: Math.floor(exit / 1000), position: "aboveBar", color: win ? "#3ecf8e" : "#ff6b7d", shape: "circle", text: trade.exit_reason || "Exit" });
    }
  });
  markers.sort((a, b) => a.time - b.time);
  const merged = [];
  markers.forEach((marker) => {
    if (merged.length && merged[merged.length - 1].time === marker.time) merged[merged.length - 1].text += " / " + marker.text;
    else merged.push(marker);
  });
  candlesSeries.setMarkers(merged);
  const last = prepared[prepared.length - 1];
  if (last) {
    const atGreen = last.at === last.at && last.at_lag2 === last.at_lag2 && last.at > last.at_lag2;
    chip("chip-at", "AlphaTrend", atGreen ? "green" : "red");
    chip("chip-surge", "Trend Surge", last.surge);
    const ready = $("chip-ready");
    const both = atGreen && last.surge === "bullish";
    ready.textContent = both ? "Both green = ready" : "Both green = not yet";
    ready.className = "chip " + (both ? "green" : "");
  }
}

function paintEquity(points) {
  if (typeof Chart === "undefined") return;
  const labels = (points || []).map((p) => new Date(p.ts).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }));
  const values = (points || []).map((p) => p.equity_usdt);
  if (!equityChart) {
    equityChart = new Chart($("equity"), {
      type: "line",
      data: { labels, datasets: [{ data: values, borderColor: "#9ec1ff", backgroundColor: "rgba(158,193,255,0.18)", fill: true, tension: 0.2, pointRadius: 0 }] },
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { display: false }, y: { ticks: { color: "#aeb8c6" }, grid: { color: "rgba(127,127,127,0.15)" } } } },
    });
  } else {
    equityChart.data.labels = labels;
    equityChart.data.datasets[0].data = values;
    equityChart.update();
  }
}

function paintTrades(trades) {
  const box = $("trades");
  box.replaceChildren();
  const closed = (trades || []).filter((t) => t.exit_reason || t.status === "closed");
  if (!closed.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No closed paper trades yet.";
    box.appendChild(p);
    return;
  }
  closed.slice().reverse().slice(0, 30).forEach((trade) => {
    const row = document.createElement("div");
    row.className = "trade";
    const net = Number(trade.net_pnl_usdt) || 0;
    row.textContent = (trade.side || "long") + " · " + (trade.exit_reason || "open") + " · " + usdt(net) + " · fees " + usdt(trade.fees_usdt || 0);
    row.classList.add(net >= 0 ? "up" : "down");
    box.appendChild(row);
  });
}

async function boot() {
  const [state, trades, equity, bars] = await Promise.all([
    loadJson("data/state.json"),
    loadJson("data/trades.json"),
    loadJson("data/equity.json"),
    klines("5m", 400).catch(() => []),
  ]);
  const book = state || {};
  const pos = book.position;
  const gbp = pos ? ((bars.at(-1)?.close || pos.entry_price) - pos.entry_price) * pos.qty / (book.usd_per_gbp || 1.27) : 0;
  $("hero-kicker").textContent = pos ? "Long " + Number(pos.qty).toFixed(2) + " SOL" : (book.bot_enabled === false ? "Paused" : "Flat");
  $("hero-gbp").textContent = pos ? money(gbp) : money(0);
  $("hero-gbp").className = "hero-num " + (gbp > 0 ? "up" : gbp < 0 ? "down" : "");
  $("hero-usdt").textContent = pos ? usdt(((bars.at(-1)?.close || pos.entry_price) - pos.entry_price) * pos.qty) : usdt(0);
  $("hero-meta").textContent = book.last_event || "Waiting for the first cloud tick";
  $("fresh").textContent = age(book.last_tick_ms) + (book.bot_enabled === false ? " · paused" : "");
  $("source").textContent = book.price_source || "Prices: Binance spot via data-api.binance.vision. Not the futures book.";
  const closed = (trades || []).filter((t) => t.net_pnl_usdt != null && t.exit_reason);
  const wins = closed.filter((t) => t.net_pnl_usdt > 0).length;
  const fees = closed.reduce((s, t) => s + (Number(t.fees_usdt) || 0), 0);
  $("win").textContent = closed.length ? Math.round(100 * wins / closed.length) + "%" : "—";
  $("fees").textContent = usdt(fees);
  const dayKey = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const day = book.daily_realised ? book.daily_realised[dayKey] || 0 : 0;
  $("today").textContent = money(day / (book.usd_per_gbp || 1.27));
  $("count").textContent = String(closed.length);
  paintChart(bars, trades || []);
  paintEquity(equity || []);
  paintTrades(trades || []);
  const box = $("controls");
  box.replaceChildren();
  box.append("From the phone: ");
  if (book.actions_url) {
    const link = document.createElement("a");
    link.href = book.actions_url;
    link.textContent = "Run the tick now";
    box.append(link);
  } else {
    box.append("open this repository on GitHub, then Actions, Tick, Run workflow. ");
  }
  box.append(" To pause, set the repository variable BOT_ENABLED to false, or set bot_enabled to false in config.yaml. Telegram cannot steer this bot in real time. " + (book.strategy_label || ""));
}

document.querySelectorAll(".tab").forEach((button) => {
  button.onclick = () => {
    document.querySelectorAll(".tab").forEach((item) => item.classList.remove("on"));
    button.classList.add("on");
    $("desk").hidden = button.dataset.tab !== "desk";
    $("whatif").hidden = button.dataset.tab !== "whatif";
  };
});

$("replay").onclick = async () => {
  $("replay-detail").textContent = "Loading 30 days of spot candles…";
  const interval = $("tf").value;
  const end = Date.now();
  const start = end - 30 * 86400000;
  let cursor = start;
  const all = [];
  while (cursor < end) {
    const url = "https://data-api.binance.vision/api/v3/klines?symbol=SOLUSDT&interval=" + interval + "&startTime=" + cursor + "&endTime=" + end + "&limit=1000";
    const batch = await fetch(url).then((r) => r.json());
    if (!batch.length) break;
    batch.forEach((row) => all.push({ open_time: row[0], open: +row[1], high: +row[2], low: +row[3], close: +row[4], volume: +row[5], close_time: row[6] }));
    const next = batch[batch.length - 1][0] + 1;
    if (next <= cursor) break;
    cursor = next;
    if (batch.length < 1000) break;
  }
  const fx = await fetch("https://open.er-api.com/v6/latest/USD").then((r) => r.json()).catch(() => null);
  const usd = fx && fx.rates && fx.rates.GBP ? 1 / fx.rates.GBP : 1.27;
  const cfg = Object.assign(engine.defaults(), { timeframe: interval, ema_filter: $("ema").checked, volume_filter: $("vol").checked });
  const result = engine.replay(all.filter((row) => row.close_time < Date.now()), cfg, usd);
  const gbp = result.net_pnl_usdt / usd;
  $("replay-out").textContent = money(gbp);
  $("replay-out").className = "hero-num small " + (gbp >= 0 ? "up" : "down");
  $("replay-detail").textContent = result.trades.length + " trades · " + usdt(result.net_pnl_usdt) + " · spot " + interval + " · rate " + usd.toFixed(4) + " USD per GBP. This is a what-if, not the cloud book.";
};

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
boot().catch((error) => { $("hero-meta").textContent = error.message; });
