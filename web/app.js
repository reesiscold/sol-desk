const $ = (id) => document.getElementById(id);

let chart;
let candleSeries;
let lineSeries;
let slLine;
let tpLine;
let equityChart;
let authed = false;
let configFields = [];
let pollTimer = 0;
let pollCount = 0;

function gbp(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const sign = n < 0 ? "−" : "";
  return sign + "£" + Math.abs(n).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function usdt(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const sign = n < 0 ? "−" : "";
  return sign + Math.abs(n).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " USDT";
}

function signedClass(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n === 0) return "";
  return n > 0 ? "up" : "down";
}

function when(ms) {
  if (!ms) return "—";
  return new Date(ms).toLocaleString("en-GB", { timeZone: "Europe/London", hour12: false });
}

function countdown(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return m + ":" + String(r).padStart(2, "0");
}

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (response.status === 401) {
    showLogin();
    throw new Error("Sign in required.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Request failed");
  return body;
}

function showLogin() {
  $("login").hidden = false;
  $("login").classList.remove("hidden");
  $("pin").focus();
}

function hideLogin() {
  $("login").hidden = true;
  $("login").classList.add("hidden");
}

async function boot() {
  if ("serviceWorker" in navigator && location.protocol !== "http:" || location.hostname === "localhost" || location.hostname === "127.0.0.1") {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  const auth = await fetch("/api/auth/status").then((r) => r.json());
  if (auth.required && !auth.ok) {
    showLogin();
    return;
  }
  authed = true;
  hideLogin();
  await loadConfig();
  await refreshAll();
  startPolling();
}

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(tick, 2000);
}

async function tick() {
  if (!authed) return;
  try {
    await refreshStatus();
    pollCount += 1;
    if (pollCount % 3 === 0) {
      await Promise.all([refreshTrades(), refreshEquity(), refreshCandles()]);
    }
  } catch (err) {
    if (!String(err.message).includes("Sign in")) {
      $("banner").hidden = false;
      $("banner").classList.remove("hidden");
      $("banner").textContent = err.message;
    }
  }
}

async function refreshAll() {
  await refreshStatus();
  await Promise.all([refreshTrades(), refreshEquity(), refreshCandles()]);
}

function paintMoney(id, value) {
  const el = $(id);
  el.textContent = gbp(value);
  el.classList.remove("up", "down");
  const cls = signedClass(value);
  if (cls) el.classList.add(cls);
}

async function refreshStatus() {
  const s = await api("/api/status");
  $("price").textContent = s.price == null ? "—" : Number(s.price).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  $("subtitle").textContent = `${s.symbol} perpetual · ${s.timeframe} · ${s.mode === "sim" ? "simulation" : "testnet"}`;
  $("next-candle").textContent = s.connected
    ? `Next candle ${countdown(s.next_candle_ms)}`
    : "Waiting for prices";
  $("mode-pill").textContent = s.mode === "sim" ? "SIMULATION" : "TESTNET";
  $("mode-pill").className = "pill " + (s.mode === "sim" ? "warn" : "");
  $("run-pill").textContent = s.running ? "Running" : "Stopped";
  $("run-pill").className = "pill " + (s.running ? "good" : "warn");
  $("link-pill").textContent = s.connected ? `Prices · ${s.market_active || "live"}` : "Prices disconnected";
  $("link-pill").className = "pill " + (s.connected ? "good" : "bad");
  $("fx-pill").textContent = s.fx ? `${s.fx.label} · ${s.fx.source}` : "GBP rate …";
  paintMoney("unreal-gbp", s.unrealised_gbp);
  $("unreal-usdt").textContent = usdt(s.unrealised_usdt);
  paintMoney("real-gbp", s.realised_gbp);
  $("real-usdt").textContent = usdt(s.realised_usdt);
  paintMoney("equity-gbp", s.equity_gbp);
  $("equity-usdt").textContent = usdt(s.equity_usdt);
  $("win-rate").textContent = s.trades ? Math.round(s.win_rate * 100) + "%" : "—";
  $("win-detail").textContent = s.trades ? `${s.wins} wins · ${s.losses} losses · ${s.trades} trades` : "No closed trades";
  paintMoney("fees-gbp", -(s.fees_gbp || 0) || 0);
  $("fees-gbp").classList.remove("up");
  if (s.fees_gbp) $("fees-gbp").classList.add("down");
  $("fees-usdt").textContent = usdt(s.fees_usdt);
  paintMoney("day-gbp", s.daily_pnl_gbp);
  const limit = s.daily_limit_gbp ? `Limit £${Number(s.daily_limit_gbp).toLocaleString("en-GB")}` : "Daily limit off";
  $("day-detail").textContent = s.kill_switch ? "Kill switch on — " + limit : limit;
  const hint = s.cost_hint || {};
  $("cost-hint").textContent = hint.round_trip_fee_usdt
    ? `A round trip at this size costs about ${usdt(hint.round_trip_fee_usdt)} (${gbp(hint.round_trip_fee_gbp)}) in taker fees before slippage, about ${Number(hint.margin_pct).toFixed(2)}% of the margin.`
    : "";
  $("last-event").textContent = [s.market_note, s.last_event, s.last_error].filter(Boolean).join(" · ");
  const banner = $("banner");
  if (s.last_error) {
    banner.hidden = false;
    banner.classList.remove("hidden");
    banner.textContent = s.last_error;
  } else if (s.market_active && s.market_active !== "mainnet" && (s.market_note || "").includes("failed")) {
    banner.hidden = false;
    banner.classList.remove("hidden");
    banner.textContent = s.market_note;
  } else {
    banner.hidden = true;
    banner.classList.add("hidden");
  }
  $("lock").classList.toggle("hidden", !s.lan_mode);
  $("lock").hidden = !s.lan_mode;
  renderPosition(s.position);
  drawLines(s.position);
  paintChip("chip-at", "AlphaTrend", (s.indicators || {}).alphatrend);
  paintChip("chip-surge", "Trend Surge", (s.indicators || {}).trend_surge);
  const ready = $("chip-ready");
  ready.textContent = (s.indicators || {}).ready ? "Both green = ready" : "Both green = not yet";
  ready.className = "chip " + ((s.indicators || {}).ready ? "green" : "");
  $("start").disabled = !!s.running;
  $("stop").disabled = !s.running;
  $("close").disabled = !s.position;
}

function paintChip(id, name, state) {
  const el = $(id);
  const label = state === "bullish" ? "green" : state === "bearish" ? "red" : (state || "…");
  el.textContent = name + " " + label;
  el.className = "chip " + (state === "green" || state === "bullish" ? "green" : state === "red" || state === "bearish" ? "red" : state === "chop" ? "chop" : "");
}

function renderPosition(pos) {
  const box = $("position");
  box.replaceChildren();
  if (!pos) {
    box.textContent = "Flat. No open position.";
    return;
  }
  const lines = [
    `${pos.side} ${Number(pos.qty).toFixed(2)} SOL at ${Number(pos.entry).toFixed(4)}`,
    `Stop ${Number(pos.sl).toFixed(4)} · target ${Number(pos.tp).toFixed(4)}`,
    `Approx. liquidation ${Number(pos.liq).toFixed(4)}`,
    `Margin ${gbp(pos.margin_gbp)} (${usdt(pos.margin_usdt)}) at ${pos.leverage}×`,
    `Entry fee ${usdt(pos.entry_fee)} · estimated exit fee ${usdt(pos.est_exit_fee)}`,
    `Opened ${when(pos.opened_at)}`,
  ];
  for (const line of lines) {
    const p = document.createElement("p");
    p.textContent = line;
    box.appendChild(p);
  }
}

async function refreshTrades() {
  const data = await api("/api/trades");
  const body = $("trades");
  body.replaceChildren();
  const rows = data.trades || [];
  $("trades-empty").hidden = rows.length > 0;
  $("trades-empty").classList.toggle("hidden", rows.length > 0);
  for (const trade of rows) {
    const tr = document.createElement("tr");
    const cells = [
      when(trade.entry_time),
      trade.exit_time ? when(trade.exit_time) : "open",
      trade.side,
      Number(trade.qty).toFixed(2),
      Number(trade.entry_price).toFixed(4),
      trade.exit_price == null ? "—" : Number(trade.exit_price).toFixed(4),
      trade.gross_pnl_usdt == null ? "—" : Number(trade.gross_pnl_usdt).toFixed(2),
      trade.fees_usdt == null ? Number(trade.entry_fee || 0).toFixed(2) : Number(trade.fees_usdt).toFixed(2),
      trade.slippage_usdt == null ? "—" : Number(trade.slippage_usdt).toFixed(2),
      trade.net_pnl_usdt == null ? "—" : Number(trade.net_pnl_usdt).toFixed(2),
      trade.net_pnl_gbp == null ? "—" : Number(trade.net_pnl_gbp).toFixed(2),
      trade.exit_reason || trade.status,
    ];
    cells.forEach((value, index) => {
      const td = document.createElement("td");
      td.textContent = value;
      if (index === 9 || index === 10) {
        const n = Number(index === 9 ? trade.net_pnl_usdt : trade.net_pnl_gbp);
        if (n > 0) td.classList.add("up");
        if (n < 0) td.classList.add("down");
      }
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }
}

async function refreshEquity() {
  const data = await api("/api/equity");
  const points = data.points || [];
  if (typeof Chart === "undefined") return;
  const labels = points.map((p) => new Date(p.ts).toLocaleString("en-GB", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" }));
  const values = points.map((p) => p.equity_usdt);
  if (!equityChart) {
    equityChart = new Chart($("equity"), {
      type: "line",
      data: { labels, datasets: [{ data: values, borderColor: "#8eb7ff", backgroundColor: "rgba(142,183,255,0.15)", fill: true, tension: 0.15, pointRadius: 0 }] },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: "#b0bccb", maxTicksLimit: 6 }, grid: { color: "#243041" } },
          y: { ticks: { color: "#b0bccb" }, grid: { color: "#243041" } },
        },
      },
    });
  } else {
    equityChart.data.labels = labels;
    equityChart.data.datasets[0].data = values;
    equityChart.update("none");
  }
}

function ensureChart() {
  if (chart || typeof LightweightCharts === "undefined") {
    if (typeof LightweightCharts === "undefined") {
      $("chart-fallback").hidden = false;
      $("chart-fallback").classList.remove("hidden");
    }
    return;
  }
  chart = LightweightCharts.createChart($("chart"), {
    layout: { background: { color: "#151b24" }, textColor: "#b0bccb" },
    grid: { vertLines: { color: "#243041" }, horzLines: { color: "#243041" } },
    timeScale: { timeVisible: true, secondsVisible: false },
    rightPriceScale: { borderColor: "#2c3848" },
    crosshair: { mode: 0 },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: "#3ecf8e", downColor: "#ff6b7d",
    borderUpColor: "#3ecf8e", borderDownColor: "#ff6b7d",
    wickUpColor: "#3ecf8e", wickDownColor: "#ff6b7d",
  });
  lineSeries = chart.addLineSeries({ color: "#8eb7ff", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
  window.__ribbonSeries = [0, 1, 2, 3, 4].map((i) => chart.addLineSeries({
    color: ["#9aa6b2", "#7f8b99", "#6a7684", "#556070", "#3ecf8e"][i],
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  }));
  new ResizeObserver(() => {
    const box = $("chart").getBoundingClientRect();
    chart.applyOptions({ width: box.width, height: box.height });
  }).observe($("chart"));
}

async function refreshCandles() {
  ensureChart();
  if (!candleSeries) return;
  const data = await api("/api/candles");
  candleSeries.setData(data.candles || []);
  lineSeries.setData(data.line || []);
  const ribbons = data.ribbons || {};
  (window.__ribbonSeries || []).forEach((series, index) => {
    series.setData(ribbons["ribbon_" + (index + 1)] || []);
  });
  candleSeries.setMarkers(data.markers || []);
  if ((data.candles || []).length && !chart._fitted) {
    chart.timeScale().fitContent();
    chart._fitted = true;
  }
}

function drawLines(pos) {
  if (!candleSeries) return;
  if (slLine) candleSeries.removePriceLine(slLine);
  if (tpLine) candleSeries.removePriceLine(tpLine);
  slLine = null;
  tpLine = null;
  if (!pos) return;
  slLine = candleSeries.createPriceLine({ price: pos.sl, color: "#ff6b7d", lineStyle: 2, title: "stop" });
  tpLine = candleSeries.createPriceLine({ price: pos.tp, color: "#3ecf8e", lineStyle: 2, title: "target" });
}

async function loadConfig() {
  const data = await api("/api/config");
  configFields = data.fields || [];
  const form = $("config-form");
  form.replaceChildren();
  for (const field of configFields) {
    const label = document.createElement("label");
    label.className = "field" + (field.type === "bool" ? " check" : "");
    const span = document.createElement("span");
    span.textContent = field.label;
    const input = field.type === "select" ? document.createElement("select") : document.createElement("input");
    input.id = "cfg-" + field.key;
    input.name = field.key;
    if (field.type === "bool") {
      input.type = "checkbox";
      input.checked = !!data.values[field.key];
      label.append(input, span);
    } else if (field.type === "select") {
      for (const option of field.options || []) {
        const opt = document.createElement("option");
        opt.value = option;
        opt.textContent = option;
        if (String(data.values[field.key]) === String(option)) opt.selected = true;
        input.appendChild(opt);
      }
      label.append(span, input);
    } else {
      input.type = "number";
      input.step = field.step || "any";
      if (field.min) input.min = field.min;
      if (field.max) input.max = field.max;
      input.value = data.values[field.key] ?? "";
      label.append(span, input);
    }
    form.appendChild(label);
    if (field.help) {
      const help = document.createElement("p");
      help.className = "muted";
      help.textContent = field.help;
      form.appendChild(help);
    }
  }
  const save = document.createElement("button");
  save.type = "submit";
  save.className = "primary";
  save.textContent = "Save settings";
  form.appendChild(save);
}

function readConfig() {
  const values = {};
  for (const field of configFields) {
    const input = $("cfg-" + field.key);
    if (!input) continue;
    if (field.type === "bool") values[field.key] = input.checked;
    else if (field.type === "select") values[field.key] = input.value;
    else values[field.key] = input.value === "" ? null : Number(input.value);
  }
  return values;
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    await api("/api/auth/login", { method: "POST", body: JSON.stringify({ pin: $("pin").value }) });
    authed = true;
    hideLogin();
    await loadConfig();
    await refreshAll();
    startPolling();
  } catch (err) {
    $("login-error").textContent = err.message;
  }
});

$("config-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("config-msg").textContent = "Saving…";
  try {
    await api("/api/config", { method: "POST", body: JSON.stringify({ values: readConfig() }) });
    $("config-msg").textContent = "Saved. Candle size, price source, and mode reconnect on their own. Port and LAN access need a restart.";
  } catch (err) {
    $("config-msg").textContent = err.message;
  }
});

async function command(path) {
  try {
    await api(path, { method: "POST", body: "{}" });
    await refreshStatus();
  } catch (err) {
    $("banner").hidden = false;
    $("banner").classList.remove("hidden");
    $("banner").textContent = err.message;
  }
}

$("start").addEventListener("click", () => command("/api/bot/start"));
$("stop").addEventListener("click", () => command("/api/bot/stop"));
$("close").addEventListener("click", () => {
  if (confirm("Close the open position at the current price?")) command("/api/position/close");
});
$("lock").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST", body: "{}" }).catch(() => {});
  authed = false;
  showLogin();
});

boot().catch((err) => {
  $("banner").hidden = false;
  $("banner").classList.remove("hidden");
  $("banner").textContent = "The desk did not answer. Is the program still running? " + err.message;
});
