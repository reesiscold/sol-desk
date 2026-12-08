/* Shared paper-strategy math. Matches bot/simulate.py and bot/trend_surge.py.
   Trend Surge is a reimplementation of GapAlgo's published description, not the closed Pine source. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.SolEngine = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const TIMEFRAMES = { "1m": 60000, "3m": 180000, "5m": 300000, "15m": 900000, "30m": 1800000, "1h": 3600000 };

  function defaults() {
    return {
      timeframe: "5m",
      margin_per_trade_gbp: 1500,
      leverage: 10,
      max_open_positions: 1,
      starting_balance_gbp: 10000,
      stop_mode: "atr",
      target_mode: "off",
      atr_period: 14,
      stop_atr_mult: 1.8,
      target_atr_mult: 3.2,
      stop_percent: 0.8,
      target_percent: 1.6,
      cooldown_candles: 3,
      daily_max_loss_gbp: 300,
      maintenance_margin_rate: 0.005,
      taker_fee_rate: 0.0005,
      slippage_bps: 2,
      allow_shorts: false,
      entry_mode: "trend_surge",
      alphatrend_period: 14,
      alphatrend_coeff: 1.5,
      alphatrend_use_rsi: false,
      ema_filter: false,
      ema_period: 200,
      volume_filter: false,
      volume_sma_period: 20,
      volume_multiplier: 1.2,
      surge_fast: 21,
      surge_slow: 55,
      surge_slope_bars: 3,
      surge_chop_sensitivity: 1,
      surge_chop_lookback: 100,
      surge_strength_lookback: 200,
      ribbon_1: 8, ribbon_2: 13, ribbon_3: 21, ribbon_4: 34, ribbon_5: 55,
      step_size: 0.01, min_qty: 0.01, max_qty: 6000, tick_size: 0.01, min_notional: 5,
    };
  }

  const finite = (v) => typeof v === "number" && v === v && v !== Infinity && v !== -Infinity;

  function ema(values, period) {
    const out = values.map(() => NaN);
    if (period <= 0 || values.length < period) return out;
    let seed = 0;
    for (let i = 0; i < period; i++) seed += values[i];
    out[period - 1] = seed / period;
    const alpha = 2 / (period + 1);
    for (let i = period; i < values.length; i++) out[i] = alpha * values[i] + (1 - alpha) * out[i - 1];
    return out;
  }

  function rollingSum(values, period) {
    const out = values.map(() => NaN);
    for (let i = period - 1; i < values.length; i++) {
      let total = 0;
      let bad = false;
      for (let j = i - period + 1; j <= i; j++) {
        if (!finite(values[j])) { bad = true; break; }
        total += values[j];
      }
      if (!bad) out[i] = total;
    }
    return out;
  }

  function sma(values, period) {
    if (!period) return values.map(() => NaN);
    return rollingSum(values, period).map((v) => (finite(v) ? v / period : NaN));
  }

  function wilder(values, period) {
    const out = values.map(() => NaN);
    let count = 0;
    let acc = 0;
    let started = false;
    let prev = NaN;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (!finite(v)) {
        started = false;
        prev = NaN;
        count = 0;
        acc = 0;
        continue;
      }
      if (!started) {
        count += 1;
        acc += v;
        if (count === period) {
          prev = acc / period;
          out[i] = prev;
          started = true;
        }
      } else {
        prev = (prev * (period - 1) + v) / period;
        out[i] = prev;
      }
    }
    return out;
  }

  function atr(high, low, close, period) {
    const tr = close.map((_, i) => {
      if (i === 0) return NaN;
      return Math.max(high[i] - low[i], Math.abs(high[i] - close[i - 1]), Math.abs(low[i] - close[i - 1]));
    });
    return wilder(tr, period);
  }

  function rsi(close, period) {
    const delta = close.map((v, i) => (i === 0 ? NaN : v - close[i - 1]));
    const gain = delta.map((v) => (finite(v) ? Math.max(v, 0) : NaN));
    const loss = delta.map((v) => (finite(v) ? Math.max(-v, 0) : NaN));
    const avgGain = wilder(gain, period);
    const avgLoss = wilder(loss, period);
    return close.map((_, i) => {
      const g = avgGain[i];
      const l = avgLoss[i];
      if (!finite(g) || !finite(l)) return NaN;
      if (g === 0 && l === 0) return 50;
      if (l === 0 && g > 0) return 100;
      if (g === 0 && l > 0) return 0;
      return 100 - 100 / (1 + g / l);
    });
  }

  function mfi(high, low, close, volume, period) {
    const typical = close.map((c, i) => (high[i] + low[i] + c) / 3);
    const pos = typical.map(() => NaN);
    const neg = typical.map(() => NaN);
    for (let i = 1; i < close.length; i++) {
      const raw = typical[i] * volume[i];
      pos[i] = typical[i] > typical[i - 1] ? raw : 0;
      neg[i] = typical[i] < typical[i - 1] ? raw : 0;
    }
    const posSum = rollingSum(pos, period);
    const negSum = rollingSum(neg, period);
    return close.map((_, i) => {
      const p = posSum[i];
      const n = negSum[i];
      if (!finite(p) || !finite(n)) return NaN;
      if (p === 0 && n === 0) return 50;
      if (n === 0 && p > 0) return 100;
      return 100 - 100 / (1 + p / n);
    });
  }

  function alphatrend(high, low, close, volume, period, coeff, useRsi) {
    const a = atr(high, low, close, period);
    const noVolume = volume.every((v) => !v);
    const osc = useRsi || noVolume ? rsi(close, period) : mfi(high, low, close, volume, period);
    const up = low.map((v, i) => v - a[i] * coeff);
    const down = high.map((v, i) => v + a[i] * coeff);
    const at = close.map(() => 0);
    for (let i = 1; i < close.length; i++) {
      const prev = at[i - 1];
      if (!finite(osc[i]) || !finite(up[i]) || !finite(down[i])) {
        at[i] = prev;
        continue;
      }
      if (osc[i] >= 50) at[i] = up[i] < prev ? prev : up[i];
      else at[i] = down[i] > prev ? prev : down[i];
    }
    return { at, atr: a, osc };
  }

  function signals(at, warmup) {
    const sig = at.map(() => 0);
    const start = Math.max(3, warmup);
    for (let i = start; i < at.length; i++) {
      if (!finite(at[i]) || !finite(at[i - 2])) continue;
      if (at[i] > at[i - 2] && at[i - 1] <= at[i - 3]) sig[i] = 1;
      else if (at[i] < at[i - 2] && at[i - 1] >= at[i - 3]) sig[i] = -1;
    }
    return sig;
  }

  function trendSurge(close, cfg) {
    const fast = ema(close, cfg.surge_fast);
    const slow = ema(close, cfg.surge_slow);
    const separation = close.map((price, i) => (price > 0 && finite(fast[i]) && finite(slow[i]) ? ((fast[i] - slow[i]) / price) * 100 : NaN));
    const absSep = separation.map((v) => Math.abs(v));
    const baseline = sma(absSep, cfg.surge_chop_lookback);
    const state = close.map(() => "chop");
    const strength = close.map(() => NaN);
    for (let i = 0; i < close.length; i++) {
      if (!finite(separation[i]) || !finite(baseline[i])) continue;
      const confirmed = absSep[i] > cfg.surge_chop_sensitivity * baseline[i] && baseline[i] > 0;
      let rising = false;
      let falling = false;
      const n = cfg.surge_slope_bars;
      if (n > 0 && i >= n && finite(slow[i]) && finite(slow[i - n])) {
        rising = slow[i] > slow[i - n];
        falling = slow[i] < slow[i - n];
      }
      if (confirmed && fast[i] > slow[i] && rising) state[i] = "bullish";
      else if (confirmed && fast[i] < slow[i] && falling) state[i] = "bearish";
      else state[i] = "chop";
      const look = cfg.surge_strength_lookback;
      if (i + 1 >= look) {
        let lo = Infinity;
        let hi = -Infinity;
        let ok = true;
        for (let j = i - look + 1; j <= i; j++) {
          if (!finite(absSep[j])) { ok = false; break; }
          lo = Math.min(lo, absSep[j]);
          hi = Math.max(hi, absSep[j]);
        }
        if (ok) strength[i] = Math.abs(hi - lo) < 1e-12 ? 0 : (absSep[i] - lo) / (hi - lo);
      }
    }
    return { fast, slow, separation, state, strength };
  }

  function roundTick(value, tick) {
    return Math.round(value / tick) * tick;
  }

  function floorStep(value, step) {
    const scaled = Math.floor(value / step + 1e-9);
    return Math.round(scaled * step * 1e8) / 1e8;
  }

  function stops(side, entry, atrValue, cfg) {
    const tick = cfg.tick_size || 0.01;
    let stopDist;
    if (cfg.stop_mode === "atr") {
      if (!(atrValue > 0)) return null;
      stopDist = atrValue * cfg.stop_atr_mult;
    } else stopDist = entry * cfg.stop_percent / 100;
    let targetDist = null;
    if (cfg.target_mode === "atr") {
      if (!(atrValue > 0)) return null;
      targetDist = atrValue * cfg.target_atr_mult;
    } else if (cfg.target_mode === "percent") targetDist = entry * cfg.target_percent / 100;
    let sl;
    let tp = 0;
    if (side === "long") {
      sl = roundTick(entry - stopDist, tick);
      if (targetDist != null) tp = roundTick(entry + targetDist, tick);
      if (sl >= entry) sl = roundTick(entry - tick, tick);
      if (targetDist != null && tp <= entry) tp = roundTick(entry + tick, tick);
    } else {
      sl = roundTick(entry + stopDist, tick);
      if (targetDist != null) tp = roundTick(entry - targetDist, tick);
      if (sl <= entry) sl = roundTick(entry + tick, tick);
      if (targetDist != null && tp >= entry) tp = roundTick(entry - tick, tick);
    }
    if (sl <= 0) return null;
    return { sl, tp };
  }

  function londonDay(ms) {
    return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(ms));
  }

  function slip(side, isEntry, price, bps) {
    const rate = bps / 10000;
    if (side === "long") return isEntry ? price * (1 + rate) : price * (1 - rate);
    return isEntry ? price * (1 - rate) : price * (1 + rate);
  }

  function prepare(candles, cfg) {
    const high = candles.map((c) => c.high);
    const low = candles.map((c) => c.low);
    const close = candles.map((c) => c.close);
    const volume = candles.map((c) => c.volume);
    let warmup = Math.max(cfg.alphatrend_period * 3, 3);
    if (cfg.ema_filter) warmup = Math.max(warmup, cfg.ema_period);
    const wave = alphatrend(high, low, close, volume, cfg.alphatrend_period, cfg.alphatrend_coeff, cfg.alphatrend_use_rsi);
    const sig = signals(wave.at, warmup);
    for (let i = 0; i < sig.length; i++) {
      if (!finite(wave.atr[i]) || !finite(wave.osc[i])) sig[i] = 0;
    }
    const stopAtr = atr(high, low, close, cfg.atr_period);
    const surge = trendSurge(close, cfg);
    const ribbons = [cfg.ribbon_1, cfg.ribbon_2, cfg.ribbon_3, cfg.ribbon_4, cfg.ribbon_5].map((len) => ema(close, len));
    const emaLine = ema(close, cfg.ema_period);
    const volSma = sma(volume, cfg.volume_sma_period);
    return candles.map((c, i) => ({
      ...c,
      at: wave.at[i],
      at_lag2: i >= 2 ? wave.at[i - 2] : NaN,
      atr: wave.atr[i],
      stop_atr: stopAtr[i],
      signal: sig[i],
      surge: surge.state[i],
      surge_strength: surge.strength[i],
      ema: emaLine[i],
      vol_sma: volSma[i],
      ribbon: ribbons.map((series) => series[i]),
    }));
  }

  function protective(pos, open, high, low) {
    if (pos.side === "long") {
      const hitSl = low <= pos.sl;
      const hitTp = pos.tp > 0 && high >= pos.tp;
      const hitLiq = pos.liq > 0 && low <= pos.liq;
      const beyond = pos.liq > 0 && pos.sl <= pos.liq;
      if (pos.liq > 0 && open <= pos.liq) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
      if (hitLiq && beyond) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
      if ((hitSl || (hitLiq && beyond)) && hitTp) {
        if (open < pos.sl) return { reason: "STOP", ref: open, slip: true };
        return { reason: "STOP", ref: pos.sl, slip: true };
      }
      if (hitLiq && !hitSl) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
      if (hitSl) return open < pos.sl ? { reason: "STOP", ref: open, slip: true } : { reason: "STOP", ref: pos.sl, slip: true };
      if (hitTp) return { reason: "TAKE_PROFIT", ref: open > pos.tp ? open : pos.tp, slip: true };
      return null;
    }
    const hitSl = high >= pos.sl;
    const hitTp = pos.tp > 0 && low <= pos.tp;
    const hitLiq = pos.liq > 0 && high >= pos.liq;
    const beyond = pos.liq > 0 && pos.sl >= pos.liq;
    if (pos.liq > 0 && open >= pos.liq) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
    if (hitLiq && beyond) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
    if ((hitSl || (hitLiq && beyond)) && hitTp) {
      return open > pos.sl ? { reason: "STOP", ref: open, slip: true } : { reason: "STOP", ref: pos.sl, slip: true };
    }
    if (hitLiq && !hitSl) return { reason: "LIQUIDATION", ref: pos.liq, slip: false };
    if (hitSl) return open > pos.sl ? { reason: "STOP", ref: open, slip: true } : { reason: "STOP", ref: pos.sl, slip: true };
    if (hitTp) return { reason: "TAKE_PROFIT", ref: open < pos.tp ? open : pos.tp, slip: true };
    return null;
  }

  function replay(candles, partial, usdPerGbp) {
    const cfg = Object.assign(defaults(), partial || {});
    const rows = prepare(candles, cfg);
    const wallet0 = cfg.starting_balance_gbp * usdPerGbp;
    let wallet = wallet0;
    let position = null;
    let cooldownUntil = 0;
    const daily = {};
    const trades = [];
    const tf = TIMEFRAMES[cfg.timeframe] || 300000;
    function canOpen(row) {
      const limit = cfg.daily_max_loss_gbp * usdPerGbp;
      const day = londonDay(row.close_time);
      if (limit > 0 && (daily[day] || 0) <= -limit) return false;
      if (row.open_time < cooldownUntil) return false;
      if (wallet < cfg.margin_per_trade_gbp * usdPerGbp) return false;
      return true;
    }
    function close(pos, plan, row) {
      const fill = plan.slip ? slip(pos.side, false, plan.ref, cfg.slippage_bps) : plan.ref;
      let gross = pos.side === "long" ? (fill - pos.entry) * pos.qty : (pos.entry - fill) * pos.qty;
      let exitFee = Math.abs(fill * pos.qty * cfg.taker_fee_rate);
      if (plan.reason === "LIQUIDATION") {
        const extra = Math.max(0, -gross) + exitFee;
        if (extra > pos.margin) {
          exitFee = Math.min(exitFee, pos.margin);
          gross = -(pos.margin - exitFee);
        }
      }
      const net = gross - pos.entryFee - exitFee;
      wallet += gross - exitFee;
      const day = londonDay(row.close_time);
      daily[day] = (daily[day] || 0) + net;
      cooldownUntil = cfg.cooldown_candles <= 0 ? row.open_time : row.open_time + cfg.cooldown_candles * tf;
      trades.push({
        side: pos.side,
        qty: pos.qty,
        entry_price: pos.entry,
        exit_price: fill,
        exit_reason: plan.reason,
        net_pnl_usdt: net,
        fees_usdt: pos.entryFee + exitFee,
        open_time: pos.openTime,
        close_time: row.close_time,
      });
      position = null;
    }
    function open(row) {
      if (!canOpen(row) || cfg.max_open_positions < 1) return;
      const fill = slip("long", true, row.close, cfg.slippage_bps);
      let qty = floorStep((cfg.margin_per_trade_gbp * usdPerGbp * cfg.leverage) / fill, cfg.step_size);
      if (qty > cfg.max_qty) qty = floorStep(cfg.max_qty, cfg.step_size);
      if (qty < cfg.min_qty || qty * fill < cfg.min_notional) return;
      const priced = stops("long", fill, row.stop_atr, cfg);
      if (!priced) return;
      const entryFee = Math.abs(fill * qty * cfg.taker_fee_rate);
      wallet -= entryFee;
      const liq = fill * (1 - 1 / cfg.leverage + cfg.maintenance_margin_rate);
      position = {
        side: "long", qty, entry: fill, sl: priced.sl, tp: priced.tp, liq,
        margin: cfg.margin_per_trade_gbp * usdPerGbp, entryFee, openTime: row.open_time,
      };
    }
    rows.forEach((row) => {
      if (position && row.open_time > position.openTime) {
        const prot = protective(position, row.open, row.high, row.low);
        if (prot) close(position, prot, row);
        else {
          const limit = cfg.daily_max_loss_gbp * usdPerGbp;
          const mark = (row.close - position.entry) * position.qty;
          const est = Math.abs(row.close * position.qty * cfg.taker_fee_rate);
          const day = londonDay(row.close_time);
          if (limit > 0 && (daily[day] || 0) + mark - est <= -limit) close(position, { reason: "KILL_SWITCH", ref: row.close, slip: true }, row);
          else if (row.signal === -1) close(position, { reason: "SIGNAL", ref: row.close, slip: true }, row);
        }
      }
      if (!position) {
        const green = finite(row.at) && finite(row.at_lag2) && row.at > row.at_lag2;
        const want = cfg.entry_mode === "crossover" ? row.signal === 1 : green && row.surge === "bullish";
        if (want && !(cfg.ema_filter && !(row.close > row.ema)) && !(cfg.volume_filter && !(row.volume > row.vol_sma * cfg.volume_multiplier))) {
          if (cfg.stop_mode !== "atr" || finite(row.stop_atr)) open(row);
        }
      }
    });
    return {
      trades,
      states: rows.map((row) => row.surge),
      at: rows.map((row) => row.at),
      net_pnl_usdt: trades.reduce((sum, trade) => sum + trade.net_pnl_usdt, 0),
    };
  }

  return { defaults, replay, prepare, trendSurge, ema };
});
