"""EMA crossover - example strategy in simple mode (signal(P, c, i))."""
from backtester import api as bt

STRATEGY = {
    "name": "EMA crossover (simple-mode example)",
    "about": "Buy when the fast EMA crosses above the slow EMA, sell when it crosses below (an opposite cross reverses). "
             "Stop x ATR, target in R, optional breakeven. Optional trend filter: only trade in the direction of a long EMA.",
    "params": [
        bt.p("tf", "Candle minutes", 60, options=[5, 15, 30, 60, 240, 1440], group="Signal"),
        bt.p("fast", "Fast EMA", 20, min=2, max=500, group="Signal"),
        bt.p("slow", "Slow EMA", 50, min=3, max=1000, group="Signal"),
        bt.p("trend", "Trend filter EMA (0 = off)", 0, min=0, max=1000, group="Signal"),
        bt.p("stop_atr", "Stop (x ATR 14)", 2.0, min=0.1, max=20, step=0.1, group="Exits"),
        bt.p("target_r", "Target (x the stop, 0 = none)", 3.0, min=0, max=50, step=0.1, group="Exits"),
        bt.p("be_r", "Breakeven after x R (0 = off)", 0.0, min=0, max=20, step=0.1, group="Exits"),
    ],
}


def signal(P, c, i):
    fast, slow, atr = c.ema(P["fast"]), c.ema(P["slow"]), c.atr(14)
    trend = c.ema(P["trend"])[i] if P["trend"] else None
    opts = {"target_r": P["target_r"] or None, "breakeven_r": P["be_r"] or None}
    if bt.crossed_above(fast, slow, i) and (trend is None or c.close[i] > trend):
        return bt.Buy(stop=c.close[i] - P["stop_atr"] * atr[i], **opts)
    if bt.crossed_below(fast, slow, i) and (trend is None or c.close[i] < trend):
        return bt.Sell(stop=c.close[i] + P["stop_atr"] * atr[i], **opts)
    return None
