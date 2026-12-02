"""Heikin Ashi + 9 EMA (candle colour) - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Heikin Ashi + 9 EMA (candle colour)", "res": "1m",
    "about": "Long when a Heikin Ashi candle closes GREEN above the 9 EMA; exit at 2R or as soon as a RED candle closes. Short when a "
             "RED candle closes below the 9 EMA; exit at 2R or as soon as a GREEN candle closes (a red close below the EMA also "
             "opens the short). Stop beyond the signal candle. Filled at REAL prices at the next minute - not at Heikin Ashi "
             "prices, which are averages nobody can trade at (that mistake makes these strategies look amazing).",
    "params": [
        p("tf", "Chart candles (minutes)", 15, "select", options=[1, 5, 15, 30, 60, 240], group="Signal"),
        p("candles", "Candle type", "Heikin Ashi", "select", options=["Heikin Ashi", "normal"], group="Signal"),
        p("ema_len", "EMA length", 9, min=2, max=200, group="Signal"),
        p("ema_on", "EMA calculated on", "chart candles", "select", options=["chart candles", "real closes"], group="Signal"),
        p("from_hour", "Enter from hour (NY)", 0, min=0, max=23, group="Times"),
        p("to_hour", "Enter until hour (NY)", 24, min=1, max=24, group="Times"),
        p("max_trades", "Max trades per day", 50, min=1, max=200, group="Times"),
        p("tp_r", "Target (x the stop, 0 = none)", 2.0, min=0, max=10, step=0.1, group="Exits"),
        p("stop", "Stop", "signal candle", "select", options=["signal candle", "ATR"], group="Exits"),
        p("stop_buffer_atr", "Stop buffer beyond the candle (x ATR)", 0.1, min=0, max=2, step=0.05, group="Exits"),
        p("stop_atr", "Stop if 'ATR' (x ATR 14)", 1.5, min=0.2, max=10, step=0.1, group="Exits"),
        p("min_stop_atr", "Minimum stop (x ATR)", 0.3, min=0, max=5, step=0.05, group="Exits"),
        p("max_spread", "Skip if spread > x the stop", 0.5, min=0.05, max=5, step=0.05, group="Exits"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
        p("kill", "Kill switch at -% (0 = off)", 0.0, min=0, max=90, group="Guardrails"),
    ] + SIDES,
}


def run(P, b):
    """Long when a (Heikin Ashi) candle closes GREEN above the 9 EMA; exit at the target (x R) or when the first RED candle
    closes. Short: a RED candle closes below the 9 EMA; exit at the target or the first GREEN close. A red close below
    the EMA (green above) also opens the opposite trade. Stop: beyond the signal candle (real high / low) or x ATR.
    All fills at REAL prices (next minute, bid/ask or fee): Heikin Ashi prices are averages you can't trade at."""
    tf = int(P["tf"])
    cs = candles(b, tf)
    t = b["t"]
    n = len(cs)
    if n < 30:
        return {"trades": []}
    if P["candles"] == "Heikin Ashi":
        H = []
        for k, c in enumerate(cs):
            hc = (c["o"] + c["h"] + c["l"] + c["c"]) / 4
            ho = (c["o"] + c["c"]) / 2 if k == 0 else (H[-1][0] + H[-1][1]) / 2
            H.append((ho, hc))
    else:
        H = [(c["o"], c["c"]) for c in cs]
    src = [h[1] for h in H] if P["ema_on"] == "chart candles" else [c["c"] for c in cs]
    ln = int(P["ema_len"])
    kk, e_, ema = 2 / (ln + 1), None, []
    for v in src:
        e_ = v if e_ is None else e_ + kk * (v - e_)
        ema.append(e_)
    atr, a = [None] * n, None
    for k in range(1, n):
        tr = max(cs[k]["h"] - cs[k]["l"], abs(cs[k]["h"] - cs[k - 1]["c"]), abs(cs[k]["l"] - cs[k - 1]["c"]))
        a = tr if a is None else a + (tr - a) / 14
        atr[k] = a
    f_h, u_h = P["from_hour"], P["to_hour"]
    bal = start = 10000.0
    killed = False
    trades, pos = [], None
    day_key, day_n = None, 0

    def book(k2, px, why):
        nonlocal bal, pos, killed
        d, e0, sd = pos["d"], pos["e"], pos["sd"]
        R = (px - e0) * d / sd
        frac = P["risk"] / 100 * R
        bal *= 1 + frac
        trades.append(mk_trade(pos["t"], t[k2], d, e0, px, why, (px / e0 - 1) * d, R, frac))
        pos = None
        if P["kill"] > 0 and bal <= start * (1 - P["kill"] / 100):
            killed = True

    for k in range(ln + 15, n - 1):
        c = cs[k]
        if pos is not None:                                  # stop / target inside this candle (1-minute bars)
            a0 = max(pos["i"], c["i0"])
            hit = scan_exit(b, a0, pos["d"], pos["stop"], pos["tgt"], c["i1"])
            if hit:
                book(hit[0], hit[1], hit[2])
        ho, hc = H[k]
        green, red = hc > ho, hc < ho
        nxt = c["i1"] + 1
        if nxt >= b["n"] or t[nxt] - t[c["i1"]] > 30 * MIN:
            continue
        if pos is not None and ((pos["d"] > 0 and red) or (pos["d"] < 0 and green)):
            book(nxt, exit_open(b, nxt, pos["d"]), "opposite candle")
        if pos is not None or killed:
            continue
        s = 1 if (green and hc > ema[k] and P["longs"]) else -1 if (red and hc < ema[k] and P["shorts"]) else 0
        if not s or atr[k] is None:
            continue
        nd_, mi, wd = ny(t[nxt])
        h = mi / 60
        if not ((f_h <= h < u_h) if f_h < u_h else (h >= f_h or h < u_h)):
            continue
        if P.get("_blocked", NO_NEWS)(t[nxt]):
            continue
        if day_key != nd_:
            day_key, day_n = nd_, 0
        if day_n >= P["max_trades"]:
            continue
        e0 = entry_price(b, nxt, s)
        if P["stop"] == "signal candle":
            stop = (c["l"] if s > 0 else c["h"]) - s * P["stop_buffer_atr"] * atr[k]
        else:
            stop = e0 - s * P["stop_atr"] * atr[k]
        sd = (e0 - stop) * s
        if sd < P["min_stop_atr"] * atr[k]:
            sd = P["min_stop_atr"] * atr[k]
            stop = e0 - s * sd
        if sd <= 0 or (b["ao"][nxt] - b["bo"][nxt]) > P["max_spread"] * sd:
            continue
        tgt = e0 + s * P["tp_r"] * sd if P["tp_r"] > 0 else None
        pos = {"d": s, "e": e0, "t": t[nxt], "i": nxt, "stop": stop, "tgt": tgt, "sd": sd}
        day_n += 1
    if pos is not None:
        book(b["n"] - 1, exit_open(b, b["n"] - 1, pos["d"]), "end of data")
    return {"trades": trades}
