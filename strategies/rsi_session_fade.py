"""Session RSI fade - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Session RSI fade", "res": "1m",
    "about": "5-minute candles. RSI(7) climbs back above 20 -> buy, drops back below 80 -> sell, New York 08:00-15:00 weekdays. "
             "Stop 1 x ATR(14) (min $1), target 2R, close after 240 min / before 16:55 NY. Day limits +10% / -3% / 10 trades.",
    "params": [
        p("rsi_len", "RSI length", 7, min=2, max=30, group="Signal"),
        p("lo", "Buy when RSI climbs above", 20, min=5, max=45, group="Signal"),
        p("hi", "Sell when RSI drops below", 80, min=55, max=95, group="Signal"),
        p("from_hour", "From hour (NY)", 8, min=0, max=23, group="Times"),
        p("to_hour", "To hour (NY)", 15, min=1, max=24, group="Times"),
        p("sl_atr", "Stop x ATR", 1.0, min=0.3, max=5, step=0.1, group="Exits"),
        p("min_stop", "Minimum stop (price)", 1.0, min=0, max=1000, step=0.1, group="Exits"),
        p("tp_r", "Target (x the stop)", 2.0, min=0.3, max=6, step=0.1, group="Exits"),
        p("max_hold", "Close after N minutes", 240, min=5, max=1440, group="Exits"),
        p("close_before_break", "Close before the daily break", True, "bool", group="Exits"),
        p("break_at", "Daily break (HH:MM NY)", "16:55", "text", group="Exits"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
        p("day_tp", "Stop for the day after +%", 10.0, min=0, max=100, group="Guardrails"),
        p("day_sl", "Stop for the day after -%", 3.0, min=0, max=50, group="Guardrails"),
        p("max_trades", "Max trades per day", 10, min=1, max=50, group="Guardrails"),
        p("kill", "Kill switch at -%", 25.0, min=0, max=90, group="Guardrails"),
    ] + SIDES,
}


def run(P, b):
    cs = candles(b, 5)
    t = b["t"]
    rl, lo_lv, hi_lv = int(P["rsi_len"]), P["lo"], P["hi"]
    a, aa = 1 / rl, 1 / 14
    I, n, rsi, prev, atr = None, 0, None, None, None
    sigs = []
    for k, c in enumerate(cs):
        if k + 1 < len(cs) and cs[k + 1]["t"] - c["t"] > HOUR:
            I, n, rsi, prev = None, 0, None, None
        if I is None:
            I = {"pc": c["c"], "up": None, "dn": None, "atr": c["h"] - c["l"]}
            atr, n = I["atr"], 1
            continue
        dlt = c["c"] - I["pc"]
        up, dn = max(dlt, 0.0), max(-dlt, 0.0)
        I["up"] = up if I["up"] is None else (1 - a) * I["up"] + a * up
        I["dn"] = dn if I["dn"] is None else (1 - a) * I["dn"] + a * dn
        tr = max(c["h"] - c["l"], abs(c["h"] - I["pc"]), abs(c["l"] - I["pc"]))
        I["atr"] = (1 - aa) * I["atr"] + aa * tr
        I["pc"] = c["c"]
        n += 1
        prev = rsi
        rsi = 100 - 100 / (1 + I["up"] / I["dn"]) if I["dn"] > 0 else (100.0 if I["up"] > 0 else None)
        atr = I["atr"]
        s = 0
        if n >= 15 and prev is not None and rsi is not None:
            if prev < lo_lv <= rsi and P["longs"]:
                s = 1
            elif prev > hi_lv >= rsi and P["shorts"]:
                s = -1
        if s:
            sigs.append((k, s, atr))
    bal = start = 10000.0
    trades, busy_until = [], -1
    dstate = {"day": None, "start": bal, "n": 0, "halt": False}
    killed = False
    hh, mm = (int(x) for x in str(P["break_at"]).split(":"))
    brk = hh * 60 + mm
    for k, s, atr_k in sigs:
        c = cs[k]
        close_t = c["t"] + 5 * MIN
        nd_, mi, wd = ny(close_t)
        h = mi / 60
        f, u = P["from_hour"], P["to_hour"]
        if not (wd < 5 and ((f <= h < u) if f < u else (h >= f or h < u))):
            continue
        i = c["i1"] + 1
        if i >= b["n"] or i <= busy_until or t[i] - t[c["i1"]] > 10 * MIN or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        if dstate["day"] != nd_:
            dstate = {"day": nd_, "start": bal, "n": 0, "halt": False}
        if killed or dstate["halt"]:
            continue
        sd = max(P["sl_atr"] * atr_k, P["min_stop"])
        spread = b["ao"][i] - b["bo"][i]
        if spread > 0.5 * sd:
            continue
        e_ = entry_price(b, i, s)
        stop, tgt = e_ - s * sd, e_ + s * P["tp_r"] * sd
        deadline = t[i] + int(P["max_hold"]) * MIN
        # before the daily break: first minute at/after hh:mm New York on the entry's NY day
        dday, dmi, _ = ny(t[i])
        brk_t = t[i] + (brk - dmi) * MIN if P["close_before_break"] and dmi < brk else None
        if P["close_before_break"] and dmi >= brk and dmi < 18 * 60:
            continue
        dl = min(deadline, brk_t) if brk_t else deadline
        last_i = min(b["n"] - 1, first_index_at(b, dl + DAY, i))
        hit = scan_exit(b, i, s, stop, tgt, last_i, dl)
        if hit is None:
            k2 = last_i
            hit = (k2, exit_open(b, k2, s), "time")
        k2, px, why = hit
        if why == "time" and brk_t and t[k2] >= brk_t:
            why = "daily break"
        R = (px - e_) * s / sd
        frac = P["risk"] / 100 * R
        bal *= 1 + frac
        dstate["n"] += 1
        trades.append(mk_trade(t[i], t[k2], s, e_, px, why, (px / e_ - 1) * s, R, frac))
        busy_until = k2
        dp = (bal / dstate["start"] - 1) * 100
        if (P["day_tp"] > 0 and dp >= P["day_tp"]) or (P["day_sl"] > 0 and dp <= -P["day_sl"]) or dstate["n"] >= P["max_trades"]:
            dstate["halt"] = True
        if P["kill"] > 0 and bal <= start * (1 - P["kill"] / 100):
            killed = True
    return {"trades": trades}
