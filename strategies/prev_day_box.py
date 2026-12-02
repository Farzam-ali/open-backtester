"""Box theory (previous day high/low) - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Box theory (previous day high/low)", "res": "1m",
    "about": "Box = previous day's high/low (gold/forex/indices: 17:00 New York day, BTC: UTC day). 5-minute candles: "
             "sell a red candle near the top, buy a green candle near the bottom; stop just beyond the box.",
    "params": [
        p("zone", "Zone (% of box from the edge)", 20, min=1, max=50, group="Signal"),
        p("outside", "Still counts up to % outside", 20, min=0, max=100, group="Signal"),
        p("confirm", "Confirmation", "red after green", "select", options=["red after green", "any red / green"], group="Signal"),
        p("buf", "Stop beyond the box (% of box)", 5, min=0, max=50, group="Exits"),
        p("target", "Target", "box middle", "select", options=["box middle", "other side", "1R", "2R", "none"], group="Exits"),
        p("max_trades", "Max trades per day (0 = no limit)", 2, min=0, max=50, group="Signal"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
    ] + SIDES,
}


def run(P, b):
    t = b["t"]
    utc_day = is_crypto(b["sym"])
    dkey = []
    for i in range(b["n"]):
        if utc_day:
            dkey.append(t[i] // DAY)
        else:
            loc = t[i] + ny_offset(t[i]) + 7 * HOUR       # trading day starts 17:00 New York
            dkey.append(loc // DAY)
    # daily box from mid prices; stub days (< 300 minutes) ignored
    dh, dl, dn, dlast = {}, {}, {}, {}
    for i in range(b["n"]):
        k = dkey[i]
        if k not in dh:
            dh[k], dl[k], dn[k] = b["mh"][i], b["ml"][i], 0
        else:
            dh[k], dl[k] = max(dh[k], b["mh"][i]), min(dl[k], b["ml"][i])
        dn[k] += 1
        dlast[k] = i
    ks = sorted(dh)
    box, ph, pl = {}, None, None
    for k in ks:
        if ph is not None:
            box[k] = (ph, pl)
        if dn[k] >= 300:
            ph, pl = dh[k], dl[k]
    cs = candles(b, 5)
    z, out_ = P["zone"] / 100, P["outside"] / 100
    turn = P["confirm"] == "red after green"
    trades, busy, per_day = [], -1, {}
    prev = None
    for c in cs:
        k = dkey[c["i0"]]
        pc, prev = prev, c
        if k not in box:
            continue
        Hb, Lb = box[k]
        R_ = Hb - Lb
        if R_ <= 0:
            continue
        mid = (Hb + Lb) / 2
        red, green = c["c"] < c["o"], c["c"] > c["o"]
        same = pc is not None and dkey[pc["i0"]] == k
        top = c["h"] >= Hb - z * R_ and c["c"] <= Hb + out_ * R_ and c["c"] > mid
        bot = c["l"] <= Lb + z * R_ and c["c"] >= Lb - out_ * R_ and c["c"] < mid
        if turn:
            sell = top and red and same and pc["c"] > pc["o"]
            buy = bot and green and same and pc["c"] < pc["o"]
        else:
            sell, buy = top and red, bot and green
        d = 1 if (buy and P["longs"]) else -1 if (sell and P["shorts"]) else 0
        if not d:
            continue
        i = c["i1"] + 1
        if i >= b["n"] or i <= busy or dkey[i] != k or t[i] - t[i - 1] > 10 * MIN or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        end = dlast[k]
        if end - i < 10 or (P["max_trades"] > 0 and per_day.get(k, 0) >= P["max_trades"]):
            continue
        e_ = entry_price(b, i, d)
        stop = (min(Lb, c["l"]) - P["buf"] / 100 * R_) if d > 0 else (max(Hb, c["h"]) + P["buf"] / 100 * R_)
        risk = (e_ - stop) * d
        if risk <= 0:
            continue
        tg = {"box middle": mid, "other side": Hb if d > 0 else Lb, "1R": e_ + d * risk, "2R": e_ + 2 * d * risk, "none": None}[P["target"]]
        if tg is not None and (tg - e_) * d <= 0:
            continue
        hit = scan_exit(b, i, d, stop, tg, end)
        if hit is None:
            hit = (end, exit_close(b, end, d), "day end")
        k2, px, why = hit
        R = (px - e_) * d / risk
        trades.append(mk_trade(t[i], t[k2], d, e_, px, why, (px / e_ - 1) * d, R, P["risk"] / 100 * R))
        busy = k2
        per_day[k] = per_day.get(k, 0) + 1
    return {"trades": trades}
