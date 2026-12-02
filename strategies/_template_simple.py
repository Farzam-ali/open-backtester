"""TEMPLATE - simple mode. Copy this file to a new name WITHOUT the leading underscore (e.g. my_strategy.py) and edit
the copy. Files starting with _ are not loaded, so this template never shows up in the app.

Simple mode: you only decide what to do at the close of each candle. The backtester does the rest: it fills orders at
the next minute's real price (ask for buys, bid for sells, or fee + slippage), checks the stop and target on every
1-minute bar, sizes each trade by "Risk per trade %", and calculates all the statistics.

Save the file and press "Run backtest" again: changes are picked up automatically, no restart needed. If the file has
an error, the page shows the file name, line number and the error.
"""
from backtester import api as bt

STRATEGY = {
    "name": "My strategy (template)",
    "about": "Buy when the fast EMA crosses above the slow EMA, sell when it crosses below. Stop 2 x ATR, target 2R.",
    # Every setting here becomes a field on the page; its value arrives in P["key"].
    "params": [
        bt.p("tf", "Candle minutes", 15, options=[1, 5, 15, 30, 60, 240], group="Signal"),
        bt.p("fast", "Fast EMA", 20, min=2, max=500, group="Signal"),
        bt.p("slow", "Slow EMA", 50, min=3, max=1000, group="Signal"),
        bt.p("from_hour", "Enter from (New York hour)", 0, min=0, max=23, group="Times"),
        bt.p("to_hour", "Enter until (New York hour)", 24, min=1, max=24, group="Times"),
        bt.p("stop_atr", "Stop (x ATR 14)", 2.0, min=0.1, max=20, step=0.1, group="Exits"),
        bt.p("target_r", "Target (x the stop, 0 = none)", 2.0, min=0, max=50, step=0.1, group="Exits"),
    ],
    # Optional:
    # "warmup": 50,               candles to skip at the start (indicators need history)
    # "markets": ["GOLD*"],       only offer these markets (names or patterns); default: all of them
}
# "Risk per trade %" and "Take longs / Take shorts" are added automatically in simple mode.


def signal(P, c, i):
    """Called at the close of every candle. c = the candles (c.open / c.high / c.low / c.close / c.volume / c.time
    lists plus indicators), i = the index of the candle that just closed (never look at i + 1: that is the future).
    c.position is the open trade (None when flat). Return bt.Buy(...), bt.Sell(...), bt.Close() or None."""
    fast, slow, atr = c.ema(P["fast"]), c.ema(P["slow"]), c.atr(14)

    hour, minute, weekday = c.clock(i, "New York")          # time at the candle's close; weekday 0 = Monday
    if not (P["from_hour"] <= hour < P["to_hour"]):
        return None

    target_r = P["target_r"] or None                         # 0 -> no target
    if bt.crossed_above(fast, slow, i):
        return bt.Buy(stop=c.close[i] - P["stop_atr"] * atr[i], target_r=target_r)
    if bt.crossed_below(fast, slow, i):
        return bt.Sell(stop=c.close[i] + P["stop_atr"] * atr[i], target_r=target_r)
    return None
