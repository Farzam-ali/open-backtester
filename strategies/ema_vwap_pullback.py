"""EMA trend + VWAP pullback - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "EMA trend + VWAP pullback", "res": "1m",
    "about": "5-minute candles. EMA9/21 trend, close beyond session VWAP, pullback to EMA9, RSI(14) band & turning, confirmation candle, "
             "volume >= 1.2x. Stop 1.2 ATR, target 1.8 ATR. Built for crypto, works on any market.",
    "params": [
        p("tf", "Candle minutes", 5, "select", options=[1, 5, 15], group="Signal"),
        p("fast", "Fast EMA", 9, min=2, max=100, group="Signal"),
        p("slow", "Slow EMA", 21, min=3, max=300, group="Signal"),
        p("rsi_long_lo", "RSI long band from", 40, min=0, max=100, group="Signal"),
        p("rsi_long_hi", "RSI long band to", 65, min=0, max=100, group="Signal"),
        p("rsi_short_lo", "RSI short band from", 35, min=0, max=100, group="Signal"),
        p("rsi_short_hi", "RSI short band to", 60, min=0, max=100, group="Signal"),
        p("vol_mult", "Volume >= x average", 1.2, min=0, max=10, step=0.1, group="Signal"),
        p("sl_atr", "Stop x ATR", 1.2, min=0.1, max=10, step=0.1, group="Exits"),
        p("tp_atr", "Target x ATR", 1.8, min=0.1, max=20, step=0.1, group="Exits"),
        p("risk", "Risk per trade %", 0.5, min=0.05, max=5, step=0.05, group="Size"),
        p("leverage", "Max leverage", 5, min=1, max=50, group="Size"),
    ] + SIDES,
}


def run(P, b):
    cs = candles(b, int(P["tf"]))
    t = b["t"]
    closes = [c["c"] for c in cs]
    ef, es = ema_sma(closes, int(P["fast"])), ema_sma(closes, int(P["slow"]))
    r = rsi_wilder(closes, 14)
    at = atr_wilder(cs, 14)
    # session VWAP (UTC day), the last 48 candles while the day has fewer than 6 candles
    vw = []
    day, pv, vv, nday = None, 0.0, 0.0, 0
    for j, c in enumerate(cs):
        dd = c["t"] // DAY
        if dd != day:
            day, pv, vv, nday = dd, 0.0, 0.0, 0
        v = c["v"] if c["v"] > 0 else 1.0
        pv += (c["h"] + c["l"] + c["c"]) / 3 * v
        vv += v
        nday += 1
        if nday < 6:
            sub = cs[max(0, j - 47):j + 1]
            p2 = sum((x["h"] + x["l"] + x["c"]) / 3 * (x["v"] if x["v"] > 0 else 1.0) for x in sub)
            v2 = sum((x["v"] if x["v"] > 0 else 1.0) for x in sub)
            vw.append(p2 / v2)
        else:
            vw.append(pv / vv)
    bal, trades, busy = 10000.0, [], -1
    for n in range(60, len(cs)):
        if ef[n] is None or es[n] is None or r[n] is None or r[n - 1] is None or at[n] is None or es[n - 3] is None:
            continue
        c = cs[n]
        L = ef[n] >= es[n]
        trend = (ef[n] > es[n] and es[n] > es[n - 3]) if L else (ef[n] < es[n] and es[n] < es[n - 3])
        vwo = c["c"] > vw[n] if L else c["c"] < vw[n]
        rec = cs[n - 2:n + 1]
        pull = (min(x["l"] for x in rec) <= ef[n] + 0.1 * at[n]) if L else (max(x["h"] for x in rec) >= ef[n] - 0.1 * at[n])
        rok = (P["rsi_long_lo"] <= r[n] <= P["rsi_long_hi"] and r[n] > r[n - 1]) if L else (P["rsi_short_lo"] <= r[n] <= P["rsi_short_hi"] and r[n] < r[n - 1])
        conf = (c["c"] > c["o"] and c["c"] > ef[n]) if L else (c["c"] < c["o"] and c["c"] < ef[n])
        vols = [x["v"] for x in cs[n - 20:n]]
        av = sum(vols) / len(vols)
        vok = av <= 0 or c["v"] / av >= P["vol_mult"]
        if not (trend and vwo and pull and rok and conf and vok):
            continue
        d = 1 if L else -1
        if (d > 0 and not P["longs"]) or (d < 0 and not P["shorts"]):
            continue
        i = c["i1"] + 1
        if i >= b["n"] or i <= busy or t[i] - t[c["i1"]] > 10 * MIN or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        e_ = entry_price(b, i, d)
        sd, td = P["sl_atr"] * at[n], P["tp_atr"] * at[n]
        stop, tg = e_ - d * sd, e_ + d * td
        hit = scan_exit(b, i, d, stop, tg, min(b["n"] - 1, i + 7 * 1440))
        if hit is None:
            continue
        k2, px, why = hit
        R = (px - e_) * d / sd
        rf = min(P["risk"] / 100, P["leverage"] * 0.95 * sd / e_)     # risk capped by the leverage limit
        frac = rf * R
        bal *= 1 + frac
        trades.append(mk_trade(t[i], t[k2], d, e_, px, why, (px / e_ - 1) * d, R, frac))
        busy = k2
    return {"trades": trades}
