"""TEMPLATE - full mode. Copy this file to a new name WITHOUT the leading underscore and edit the copy.

Full mode gives you the raw 1-minute data and complete control: you build the candles you need, decide entries and
exits yourself and return the list of finished trades. Use it for things simple mode can't do (several positions,
scaling in, limit orders, custom exits). The built-in strategies in this folder are all full mode - read them for more.

The data (`b`) is a dict of arrays, one value per 1-minute bar:
    b["t"]                     bar start time, UTC milliseconds
    b["bo"] b["bh"] b["bl"] b["bc"]   bid open / high / low / close  (one-price data: the same as the ask)
    b["ao"] b["ah"] b["al"] b["ac"]   ask open / high / low / close
    b["mo"] b["mh"] b["ml"] b["mc"]   mid prices   (use these for signals)
    b["v"] volume, b["n"] number of bars, b["sym"] market name, b["fee"] cost per side (fraction)
Helpers (all in backtester/api.py):
    candles(b, 15)             15-minute mid candles: dicts with t, o, h, l, c, v and i0 / i1 = their first / last 1m index
    entry_price(b, i, d)       fill price for a market order at minute i (d = 1 buy, -1 sell), costs included
    scan_exit(b, i, d, stop, target, last_i)  first stop / target hit from minute i -> (index, price, reason) or None
    exit_open(b, i, d) / exit_close(b, i, d)  exit at minute i's open / close, costs included
    trade(t_in, t_out, d, entry, exit, why, R=..., frac=...)   one finished trade
    blocked(P, t)              True if no new trade may open at time t (outside the chosen dates / news filter)
    ny(t) / local(t, "London") (day number, minute of day, weekday) on that clock
"""
from backtester import api as bt

STRATEGY = {
    "name": "My full-mode strategy (template)",
    "about": "Example: buy the first 15-minute candle that closes above the previous day's high; stop at the candle's "
             "low, target 2R, closed at the end of the New York day if neither is hit. One trade a day.",
    "params": [
        bt.p("target_r", "Target (x the stop)", 2.0, min=0.1, max=20, step=0.1),
        bt.p("risk", "Risk per trade %", 1.0, min=0.1, max=10, step=0.1, group="Size"),
    ],
}


def run(P, b):
    cs = bt.candles(b, 15)
    trades = []
    prev_high, day_high, day, done, last_i = None, None, None, False, None
    for k, c in enumerate(cs):
        d_, minute, weekday = bt.ny(c["t"])
        if d_ != day:                                        # a new New York day
            prev_high, day_high, day, done = day_high, c["h"], d_, False
        else:
            day_high = max(day_high, c["h"])
        if done or prev_high is None or c["c"] <= prev_high:
            continue
        i = c["i1"] + 1                                      # enter at the next minute's open
        if i >= b["n"] or bt.blocked(P, b["t"][i]):
            continue
        done = True
        entry = bt.entry_price(b, i, 1)
        stop = c["l"]
        if entry <= stop:
            continue
        target = entry + P["target_r"] * (entry - stop)
        last_i = i
        while last_i + 1 < b["n"] and bt.ny(b["t"][last_i + 1])[0] == d_:   # last minute of this New York day
            last_i += 1
        hit = bt.scan_exit(b, i, 1, stop, target, last_i)
        j, px, why = hit if hit else (last_i, bt.exit_close(b, last_i, 1), "day end")
        R = (px - entry) / (entry - stop)
        trades.append(bt.trade(b["t"][i], b["t"][j], 1, entry, px, why, R=R, frac=P["risk"] / 100 * R))
    return {"trades": trades}
