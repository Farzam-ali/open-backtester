"""Pre-Europe range breakout - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Pre-Europe range breakout", "res": "1m",
    "about": "Range = high/low of the quiet hours before the European open (London time). From the open, the first candle that "
             "CLOSES beyond one side (a wick doesn't count) -> market order after the close: above the high buy, below the low sell. "
             "Stop = x ATR(14), target = fixed multiple of the stop, stop moved to the entry price once the trade is x R in profit. "
             "One trade a day, closed at the exit hour if neither is hit.",
    "params": [
        p("range_from", "Range from (London hour)", 0, min=0, max=23.75, step=0.25, group="Range"),
        p("range_to", "Range until = European open (London hour)", 7, min=0, max=23.75, step=0.25, group="Range"),
        p("min_cover", "Need % of range minutes with data", 60, min=0, max=100, group="Range"),
        p("max_range_atr", "Skip if range > x ATR (0 = off)", 0, min=0, max=100, step=0.5, group="Range"),
        p("tf", "Candles (minutes)", 15, "select", options=[5, 15, 30, 60], group="Signal"),
        p("clear_atr", "Close beyond by at least x ATR", 0.1, min=0, max=3, step=0.05, group="Signal"),
        p("last_entry", "Last entry (London hour)", 12, min=0, max=23.75, step=0.25, group="Signal"),
        p("weekends", "Trade weekends (crypto)", False, "bool", group="Signal"),
        p("stop_atr", "Stop (x ATR 14)", 1.5, min=0.1, max=10, step=0.1, group="Exits"),
        p("tp_r", "Target (x the stop, 0 = none)", 2.0, min=0, max=20, step=0.1, group="Exits"),
        p("be_r", "Breakeven once x R in profit (0 = off)", 1.0, min=0, max=10, step=0.1, group="Exits"),
        p("exit_hour", "Close at (London hour)", 20, min=0, max=23.75, step=0.25, group="Exits"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
    ] + SIDES,
}


def run(P, b):
    """Pre-Europe range breakout. Range = high/low of the quiet hours before the European open (London time).
    From the open until the last entry hour, the first candle that CLOSES beyond one side (by at least x ATR; a wick
    does not count) -> market order at the next minute: above the high buy, below the low sell. Stop = x ATR(14) of
    the candles, target = fixed multiple of the stop, stop moved to the entry price once the trade is x R in profit.
    One trade a day, closed at the exit hour if neither is hit."""
    tf = int(P["tf"])
    cs = candles(b, tf)
    t = b["t"]
    if len(cs) < 30:
        return {"trades": []}
    atr = atr_wilder(cs, 14)
    rf, rt = int(P["range_from"] * 60), int(P["range_to"] * 60)
    lastm, exitm = int(P["last_entry"] * 60), int(P["exit_hour"] * 60)
    lon = lambda x: x + eu_offset(x, 0)                       # noqa: E731
    span = (rt - rf) % 1440 or 1440
    days = {}                                                # London day -> [hi, lo, bars]
    for i in range(b["n"]):
        L = lon(t[i])
        m = (L % DAY) // MIN
        if (m - rf) % 1440 < span:
            d0 = (L - ((m - rf) % 1440) * MIN + span * MIN) // DAY     # the day whose session follows this range
            r = days.get(d0)
            if r is None:
                days[d0] = [b["mh"][i], b["ml"][i], 1]
            else:
                if b["mh"][i] > r[0]:
                    r[0] = b["mh"][i]
                if b["ml"][i] < r[1]:
                    r[1] = b["ml"][i]
                r[2] += 1
    trades, done, busy = [], set(), -1
    f = b.get("fee", 0.0)
    for k, c in enumerate(cs):
        if atr[k] is None:
            continue
        L = lon(c["t"] + tf * MIN)                           # candle close time, London
        day, m = L // DAY, (L % DAY) // MIN
        if day in done or (day + 3) % 7 > 4 and not P["weekends"]:
            continue
        if not (rt <= m <= lastm):
            continue
        r = days.get(day)
        if r is None or r[2] < span * P["min_cover"] / 100:
            continue
        hi, lo = r[0], r[1]
        a = atr[k]
        if P["max_range_atr"] > 0 and hi - lo > P["max_range_atr"] * a:
            done.add(day)
            continue
        d = 1 if c["c"] > hi + P["clear_atr"] * a else -1 if c["c"] < lo - P["clear_atr"] * a else 0
        if not d:
            continue
        done.add(day)                                        # first clear close decides the day
        if (d > 0 and not P["longs"]) or (d < 0 and not P["shorts"]):
            continue
        i = c["i1"] + 1
        if i >= b["n"] or i <= busy or t[i] - t[i - 1] > 30 * MIN or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        e = entry_price(b, i, d)
        sd = P["stop_atr"] * a
        stop = e - d * sd
        tgt = e + d * P["tp_r"] * sd if P["tp_r"] > 0 else None
        be = e + d * P["be_r"] * sd if P["be_r"] > 0 else None
        end_t = day * DAY + exitm * MIN
        end_t -= eu_offset(end_t, 0)
        if exitm <= rt:
            end_t += DAY
        last = first_index_at(b, end_t, i) - 1
        if last <= i:
            continue
        lo_, hi_ = (b["bl"], b["bh"]) if d > 0 else (b["al"], b["ah"])
        hit, moved = None, False
        for j in range(i, last + 1):
            if (d > 0 and lo_[j] <= stop) or (d < 0 and hi_[j] >= stop):
                op = b["bo"][j] if d > 0 else b["ao"][j]
                px = min(stop, op) if d > 0 else max(stop, op)
                hit = (j, with_fee(b, px, d), "breakeven" if moved else "stop")
                break
            if tgt is not None and ((d > 0 and hi_[j] >= tgt) or (d < 0 and lo_[j] <= tgt)):
                hit = (j, with_fee(b, tgt, d), "target")
                break
            if be is not None and not moved and ((d > 0 and hi_[j] >= be) or (d < 0 and lo_[j] <= be)):
                stop, moved = e / (1 + f) if d > 0 else e / (1 - f), True       # entry price before costs
        if hit is None:
            j = min(last + 1, b["n"] - 1)
            hit = (j, exit_open(b, j, d), "time")
        j, px, why = hit
        R = (px - e) * d / sd
        trades.append(mk_trade(t[i], t[j], d, e, px, why, (px / e - 1) * d, R, P["risk"] / 100 * R))
        busy = j
    return {"trades": trades}
