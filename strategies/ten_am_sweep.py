"""10 AM open liquidity sweep (NQ / US100) - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "10 AM open liquidity sweep (NQ / US100)", "res": "1m",
    "about": "TradingView '10AM EST Open Liquidity' rules: mark the 10:00 New York open and the overnight high/low (16:00-09:30). "
             "If the overnight high was swept and the overnight low not: short when a strong bearish candle (body > 55% of its range) "
             "closes back below the 10:00 open, 10:00-15:30. Mirror for longs. Stop above the last 5 candles' high, target the "
             "untouched overnight low (min 1.5 R), max 2 trades a day, everything closed at 15:55 New York.",
    "params": [
        p("tf", "Chart candles (minutes)", 5, "select", options=[1, 3, 5], group="Signal"),
        p("levels", "Liquidity that must be swept", "overnight high/low", "select",
          options=["overnight high/low", "overnight + previous session"], group="Signal"),
        p("body_pct", "Strong candle: body > % of range", 55, min=0, max=100, group="Signal"),
        p("rb_filter", "Require a rejection block (wick pivot) touched first", False, "bool", group="Rejection block"),
        p("rb_pivot", "Rejection block pivot strength", 3, min=1, max=10, group="Rejection block"),
        p("rb_wick", "Rejection block wick >= x body", 1.5, min=0.5, max=10, step=0.1, group="Rejection block"),
        p("rb_lookback", "Rejection block within last N candles", 12, min=1, max=100, group="Rejection block"),
        p("first", "Trade from (HHMM New York)", 1000, min=930, max=1559, group="Times"),
        p("last", "Until (HHMM New York)", 1530, min=930, max=1600, group="Times"),
        p("flatten", "Close everything at (HHMM New York)", 1555, min=930, max=1659, group="Times"),
        p("max_trades", "Max trades per day", 2, min=1, max=5, group="Times"),
        p("stop_lookback", "Stop beyond the last N candles", 5, min=1, max=50, group="Exits"),
        p("stop_buffer", "Stop at least % beyond the 10:00 open", 0.01, min=0, max=1, step=0.005, group="Exits"),
        p("target", "Target", "overnight high/low", "select", options=["overnight high/low", "previous session high/low", "R multiple"], group="Exits"),
        p("target_r", "Target if 'R multiple'", 2.0, min=0.5, max=10, step=0.1, group="Exits"),
        p("min_rr", "Skip if reward/risk below", 1.5, min=0, max=10, step=0.1, group="Exits"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
    ] + SIDES,
}


def run(P, b):
    tf = int(P["tf"])
    cs = candles(b, tf)
    t = b["t"]
    nyt = [ny(c["t"]) for c in cs]                         # (day, minute of day, weekday) in New York
    L = int(P["rb_pivot"])
    # rejection blocks on the chart candles: pivot candle with a long wick (wick >= ratio x body)
    rb_bear, rb_bull = {}, {}                                # confirmation index -> (top, bottom)
    if P["rb_filter"]:
        for k in range(L, len(cs) - L):
            c = cs[k]
            body = max(abs(c["c"] - c["o"]), 1e-12)
            hs = [x["h"] for x in cs[k - L:k + L + 1]]
            ls = [x["l"] for x in cs[k - L:k + L + 1]]
            if c["h"] == max(hs) and hs.count(c["h"]) == 1 and c["h"] - max(c["o"], c["c"]) >= body * P["rb_wick"]:
                rb_bear[k + L] = (c["h"], max(c["o"], c["c"]))
            if c["l"] == min(ls) and ls.count(c["l"]) == 1 and min(c["o"], c["c"]) - c["l"] >= body * P["rb_wick"]:
                rb_bull[k + L] = (min(c["o"], c["c"]), c["l"])
    first, last = hhmm_min(P["first"]), hhmm_min(P["last"])
    flat = hhmm_min(P["flatten"])
    buf = P["stop_buffer"] / 100
    use_ps = P["levels"] == "overnight + previous session"
    cur_h = cur_l = psh = psl = onh = onl = None
    open10 = None
    sw = {"onh": False, "onl": False, "psh": False, "psl": False}
    trades_today, busy, prev_full, prev_on = 0, -1, False, False
    trades = []
    for k, c in enumerate(cs):
        dday, mi, wd = nyt[k]
        in_on = mi >= 960 or mi < 570                      # 16:00-09:30
        in_full = mi >= 1080 or mi < 960                   # 18:00-16:00
        new_full, new_on = in_full and not prev_full, in_on and not prev_on
        prev_full, prev_on = in_full, in_on
        if new_full:
            psh, psl, cur_h, cur_l = cur_h, cur_l, c["h"], c["l"]
        elif in_full:
            cur_h = c["h"] if cur_h is None else max(cur_h, c["h"])
            cur_l = c["l"] if cur_l is None else min(cur_l, c["l"])
        if new_on:
            onh, onl = c["h"], c["l"]
        elif in_on and onh is not None:
            onh, onl = max(onh, c["h"]), min(onl, c["l"])
        if new_full:
            open10, trades_today = None, 0
            sw = dict.fromkeys(sw, False)
        if mi == 600:
            open10 = c["o"]
        if not in_on and onh is not None:
            sw["onh"] |= c["h"] >= onh
            sw["onl"] |= c["l"] <= onl
            if psh is not None:
                sw["psh"] |= c["h"] >= psh
                sw["psl"] |= c["l"] <= psl
        if open10 is None or not (first <= mi < last) or trades_today >= P["max_trades"] or wd >= 5:
            continue
        i = c["i1"] + 1
        if i >= b["n"] or i <= busy or t[i] - t[c["i1"]] > 10 * MIN or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        hi_sw = sw["onh"] or (use_ps and sw["psh"])
        lo_sw = sw["onl"] or (use_ps and sw["psl"])
        body, rng = abs(c["c"] - c["o"]), c["h"] - c["l"]
        strong = rng > 0 and body > rng * P["body_pct"] / 100
        pc = cs[k - 1]["c"] if k else c["c"]
        d = 0
        if P["shorts"] and hi_sw and not lo_sw and c["c"] < open10 and (pc >= open10 or c["h"] >= open10) and c["c"] < c["o"] and strong:
            d = -1
        elif P["longs"] and lo_sw and not hi_sw and c["c"] > open10 and (pc <= open10 or c["l"] <= open10) and c["c"] > c["o"] and strong:
            d = 1
        if not d:
            continue
        if P["rb_filter"]:                                  # price must have traded into a fresh rejection block
            blocks = rb_bear if d < 0 else rb_bull
            ok = False
            for kk in range(max(0, k - int(P["rb_lookback"])), k + 1):
                z = blocks.get(kk)
                if z and any((cs[j]["h"] >= z[1] if d < 0 else cs[j]["l"] <= z[0]) for j in range(kk, k + 1)):
                    ok = True
                    break
            if not ok:
                continue
        lb = int(P["stop_lookback"])
        win = cs[max(0, k - lb + 1):k + 1]
        if d < 0:
            sl = max(max(x["h"] for x in win), open10 * (1 + buf))
            tp = {"overnight high/low": onl, "previous session high/low": psl, "R multiple": None}[P["target"]]
        else:
            sl = min(min(x["l"] for x in win), open10 * (1 - buf))
            tp = {"overnight high/low": onh, "previous session high/low": psh, "R multiple": None}[P["target"]]
        risk = (c["c"] - sl) * d
        if risk <= 0:
            continue
        if tp is None and P["target"] != "R multiple":
            continue
        if tp is None:
            tp = c["c"] + d * P["target_r"] * risk
        if (tp - c["c"]) * d / risk < P["min_rr"]:
            continue
        e_ = entry_price(b, i, d)
        rk = (e_ - sl) * d
        if rk <= 0 or (tp - e_) * d <= 0:
            continue
        dl = (dday * DAY + flat * MIN + tf * MIN) - ny_offset(t[i])    # close everything at the 15:55 bar's close
        last_i = min(b["n"] - 1, first_index_at(b, dl + DAY, i))
        hit = scan_exit(b, i, d, sl, tp, last_i, dl)
        if hit is None:
            hit = (last_i, exit_close(b, last_i, d), "time")
        k2, px, why = hit
        if why == "time":
            why = "session end"
        R = (px - e_) * d / rk
        trades.append(mk_trade(t[i], t[k2], d, e_, px, why, (px / e_ - 1) * d, R, P["risk"] / 100 * R))
        busy = k2
        trades_today += 1
    return {"trades": trades}
