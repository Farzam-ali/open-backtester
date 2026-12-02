"""First candle of the session - example strategy in simple mode (signal(P, c, i))."""
from backtester import api as bt

STRATEGY = {
    "name": "First candle of the session (simple-mode example)",
    "about": "When the first candle of the session closes (default: 09:30-09:35 New York), buy if it is green, sell if it "
             "is red. Stop at the other end of that candle, target 10R; still open at the closing time -> closed. One "
             "trade a day. Made for stocks / ETFs / index futures (e.g. QQQ, NQ).",
    "params": [
        bt.p("tf", "First candle (minutes)", 5, options=[1, 5, 15, 30, 60], group="Signal"),
        bt.p("open", "Session opens (HH:MM)", "09:30", group="Signal"),
        bt.p("tz", "Time zone", "New York", options=bt.TIMEZONES, group="Signal"),
        bt.p("target_r", "Target (x the stop, 0 = none)", 10.0, min=0, max=50, step=0.5, group="Exits"),
        bt.p("close_at", "Close at (HH:MM)", "15:55", group="Exits"),
    ],
    "warmup": 0,
}


def hhmm(s):
    h, m = str(s).strip().split(":")
    return int(h) * 60 + int(m)


def signal(P, c, i):
    now = c.minute_of_day(i, P["tz"])                       # time at the close of candle i
    if c.position is not None:
        return bt.Close(why="session close") if now >= hhmm(P["close_at"]) else None
    if now != hhmm(P["open"]) + P["tf"]:                    # only the candle that closes at open + tf
        return None
    o, h, l, cl = c.open[i], c.high[i], c.low[i], c.close[i]
    target_r = P["target_r"] or None
    if cl > o:
        return bt.Buy(stop=l, target_r=target_r)
    if cl < o:
        return bt.Sell(stop=h, target_r=target_r)
    return None
