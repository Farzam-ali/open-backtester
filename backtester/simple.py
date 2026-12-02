"""Simple mode: a strategy only answers "what now?" at the close of each candle; this file does the rest.

    def signal(P, c, i):
        if c.close[i] > c.ema(50)[i]:
            return Buy(stop=c.low[i], target_r=2)

At the close of candle i, signal() may return
    Buy(...) / Sell(...)   open a long / short at the next minute (real ask / bid). An opposite signal reverses.
    Close()                close the open trade at the next minute
    None                   do nothing
Buy / Sell options:
    stop=price | stop_pct=%        stop loss, checked on every 1-minute bar (a stop sizes the trade by "risk %")
    target=price | target_r=x      take profit at a price, or at x times the stop distance
    breakeven_r=x                  move the stop to the entry price once the trade is x R in profit
    max_bars=n                     close after n candles
    size=x                         without a stop: position = x times the account (default 1, no leverage)
    why="..."                      label shown in the trade list
"""
from . import engine as E


class Order:
    def __init__(self, d, stop=None, stop_pct=None, target=None, target_r=None, breakeven_r=None, max_bars=None, size=None,
                 why="signal"):
        self.d, self.stop, self.stop_pct, self.target, self.target_r = d, stop, stop_pct, target, target_r
        self.breakeven_r, self.max_bars, self.size, self.why = breakeven_r, max_bars, size, why

    def __repr__(self):
        return ("Buy" if self.d > 0 else "Sell") + "(stop=%r, target=%r)" % (self.stop, self.target)


def Buy(**kw):  # noqa: N802
    """Open a long at the next minute. See the module help for the options."""
    return Order(1, **kw)


def Sell(**kw):  # noqa: N802
    """Open a short at the next minute. See the module help for the options."""
    return Order(-1, **kw)


class Close:
    """Close the open trade at the next minute."""
    def __init__(self, why="signal"):
        self.why = why


class Position:
    """The open trade, as seen by signal() through c.position (None when flat)."""
    def __init__(self, d, entry, t, i, stop, target, be, max_bars, size, why):
        self.dir, self.entry, self.entry_time, self.i = d, entry, t, i
        self.stop, self.target, self.be, self.max_bars, self.size, self.why = stop, target, be, max_bars, size, why
        self.bars = 0                       # candles closed since the entry
        self.moved = False

    @property
    def side(self):
        return "long" if self.dir > 0 else "short"

    @property
    def is_long(self):
        return self.dir > 0

    @property
    def is_short(self):
        return self.dir < 0


class Candles:
    """The strategy's candles (mid prices) as lists, plus cached indicators. Index i = the candle that just closed.
    Lists: time (candle start, UTC ms), open, high, low, close, volume. Indicators are None until they have enough
    history. Use c.state (a dict) to remember things between calls."""

    def __init__(self, cs, b, tf):
        self._cs, self._b, self.tf = cs, b, tf
        self.time = [x["t"] for x in cs]
        self.open = [x["o"] for x in cs]
        self.high = [x["h"] for x in cs]
        self.low = [x["l"] for x in cs]
        self.close = [x["c"] for x in cs]
        self.volume = [x["v"] for x in cs]
        self.n = len(cs)
        self.market = b["sym"]
        self.position = None
        self.state = {}
        self._ind = {}

    def __len__(self):
        return self.n

    def _memo(self, key, fn):
        if key not in self._ind:
            self._ind[key] = fn()
        return self._ind[key]

    def ema(self, n, src="close"):
        """Exponential moving average (seeded with the first value)."""
        return self._memo(("ema", n, src), lambda: E.ema_first(getattr(self, src), int(n)))

    def sma(self, n, src="close"):
        return self._memo(("sma", n, src), lambda: E.sma(getattr(self, src), int(n)))

    def rsi(self, n=14):
        """Wilder's RSI of the closes."""
        return self._memo(("rsi", n), lambda: E.rsi_wilder(self.close, int(n)))

    def atr(self, n=14):
        """Wilder's average true range."""
        return self._memo(("atr", n), lambda: E.atr_wilder(self._cs, int(n)))

    def highest(self, n, src="high"):
        """Highest value of the last n candles, including this one."""
        def f():
            v, out = getattr(self, src), []
            for i in range(len(v)):
                out.append(max(v[max(0, i - n + 1):i + 1]) if i >= n - 1 else None)
            return out
        return self._memo(("hi", n, src), f)

    def lowest(self, n, src="low"):
        def f():
            v, out = getattr(self, src), []
            for i in range(len(v)):
                out.append(min(v[max(0, i - n + 1):i + 1]) if i >= n - 1 else None)
            return out
        return self._memo(("lo", n, src), f)

    def vwap(self, tz="New York", start_hour=0):
        """Volume-weighted average price, restarting every day at start_hour in time zone tz."""
        def f():
            out, num, den, day = [], 0.0, 0.0, None
            for x in self._cs:
                d = E.local(x["t"] - start_hour * E.HOUR, tz)[0]
                if d != day:
                    day, num, den = d, 0.0, 0.0
                w = x["v"] or 1.0
                num += w * (x["h"] + x["l"] + x["c"]) / 3
                den += w
                out.append(num / den)
            return out
        return self._memo(("vwap", tz, start_hour), f)

    def prev_day_high(self, tz="New York"):
        """The previous day's high, per candle (days on the clock of tz)."""
        return self._prev_day(tz)[0]

    def prev_day_low(self, tz="New York"):
        return self._prev_day(tz)[1]

    def _prev_day(self, tz):
        def f():
            hi, lo, day, ph, pl, ch, cl = [], [], None, None, None, None, None
            for x in self._cs:
                d = E.local(x["t"], tz)[0]
                if d != day:
                    if day is not None:
                        ph, pl = ch, cl
                    day, ch, cl = d, x["h"], x["l"]
                else:
                    ch, cl = max(ch, x["h"]), min(cl, x["l"])
                hi.append(ph)
                lo.append(pl)
            return hi, lo
        return self._memo(("pday", tz), f)

    def range_high(self, start, end, tz="New York"):
        """High of today's start-end time range ('HH:MM'), per candle; None until that range has ended.
        A range like 22:00-07:00 belongs to the day it ends."""
        return self._range(start, end, tz)[0]

    def range_low(self, start, end, tz="New York"):
        return self._range(start, end, tz)[1]

    def _range(self, start, end, tz):
        def f():
            a = int(str(start)[:2]) * 60 + int(str(start)[3:5])
            b = int(str(end)[:2]) * 60 + int(str(end)[3:5])
            wraps = a > b
            acc = {}
            hi, lo = [], []
            for x in self._cs:
                d, m, _ = E.local(x["t"], tz)                        # candle start
                inside = (a <= m < b) if not wraps else (m >= a or m < b)
                if inside:
                    key = d + 1 if wraps and m >= a else d
                    r = acc.get(key)
                    acc[key] = [x["h"], x["l"]] if r is None else [max(r[0], x["h"]), min(r[1], x["l"])]
                dc, mc, _ = E.local(x["t"] + self.tf * E.MIN, tz)    # candle close
                done = (b <= mc < a) if wraps else (mc >= b)      # today's range has ended (and the next hasn't begun)
                r = acc.get(dc) if done else None
                hi.append(r[0] if r else None)
                lo.append(r[1] if r else None)
            return hi, lo
        return self._memo(("range", start, end, tz), f)

    def heikin_ashi(self):
        """-> (ha_open, ha_close) lists. Only for signals: Heikin Ashi prices can't be traded."""
        def f():
            ho, hc = [], []
            for k, x in enumerate(self._cs):
                c_ = (x["o"] + x["h"] + x["l"] + x["c"]) / 4
                o_ = (x["o"] + x["c"]) / 2 if k == 0 else (ho[-1] + hc[-1]) / 2
                ho.append(o_)
                hc.append(c_)
            return ho, hc
        return self._memo(("ha",), f)

    def clock(self, i, tz="New York"):
        """(hour, minute, weekday 0=Mon) at the CLOSE of candle i, on the clock of tz (see TIMEZONES)."""
        _, m, wd = E.local(self.time[i] + self.tf * E.MIN, tz)
        return m // 60, m % 60, wd

    def minute_of_day(self, i, tz="New York"):
        """Minutes after midnight at the close of candle i (e.g. 9:35 -> 575)."""
        return E.local(self.time[i] + self.tf * E.MIN, tz)[1]

    def day(self, i, tz="New York"):
        """Day number of candle i's start on the clock of tz (changes when a new day starts)."""
        return E.local(self.time[i], tz)[0]

    def date(self, i):
        return E.iso(self.time[i])[:10]


def run_simple(S, P, b):
    spec = S["spec"]
    tf = int(P.get("tf") or P.get("timeframe") or spec.get("timeframe") or 15)
    cs = E.candles(b, tf)
    c = Candles(cs, b, tf)
    sig = S["fn"]
    blocked = P.get("_blocked", E.NO_NEWS)
    risk = float(P.get("risk", 1.0)) / 100
    longs, shorts = P.get("longs", True), P.get("shorts", True)
    warm = int(spec.get("warmup", 50))
    max_gap = (tf + int(spec.get("max_gap_minutes", 30))) * E.MIN
    t, n = b["t"], b["n"]
    f = b.get("fee", 0.0)
    trades = []
    pos = None

    def close(i, px, why):
        nonlocal pos
        d, e = pos.dir, pos.entry
        ret = (px / e - 1) * d
        if pos.stop0 is not None:
            R = (px - e) * d / pos.sd
            frac = risk * R
        else:
            R, frac = None, (pos.size or 1.0) * ret
        trades.append(E.mk_trade(pos.entry_time, t[i], d, e, px, why, ret, R, frac))
        pos = None

    def open_(o, i):
        d = o.d
        e = E.entry_price(b, i, d)
        stop = o.stop if o.stop is not None else (e * (1 - d * o.stop_pct / 100) if o.stop_pct else None)
        if stop is not None and (e - stop) * d <= 0:
            return None                                       # the price is already past the stop: skip
        sd = (e - stop) * d if stop is not None else None
        tgt = o.target if o.target is not None else (e + d * o.target_r * sd if (o.target_r and sd) else None)
        if tgt is not None and (tgt - e) * d <= 0:
            return None                                       # already past the target: skip
        be = e + d * o.breakeven_r * sd if (o.breakeven_r and sd) else None
        p_ = Position(d, e, t[i], i, stop, tgt, be, o.max_bars, o.size, o.why)
        p_.stop0, p_.sd = stop, sd
        return p_

    for k, ck in enumerate(cs):
        if pos is not None:                                   # stop / target / breakeven on the 1-minute bars
            lo_, hi_ = (b["bl"], b["bh"]) if pos.dir > 0 else (b["al"], b["ah"])
            d = pos.dir
            for j in range(max(pos.i, ck["i0"]), ck["i1"] + 1):
                if pos.stop is not None and ((d > 0 and lo_[j] <= pos.stop) or (d < 0 and hi_[j] >= pos.stop)):
                    op = b["bo"][j] if d > 0 else b["ao"][j]
                    px = min(pos.stop, op) if d > 0 else max(pos.stop, op)
                    close(j, E.with_fee(b, px, d), "breakeven" if pos.moved else "stop")
                    break
                if pos.target is not None and ((d > 0 and hi_[j] >= pos.target) or (d < 0 and lo_[j] <= pos.target)):
                    close(j, E.with_fee(b, pos.target, d), "target")
                    break
                if pos.be is not None and not pos.moved and ((d > 0 and hi_[j] >= pos.be) or (d < 0 and lo_[j] <= pos.be)):
                    pos.stop, pos.moved = (pos.entry / (1 + f) if d > 0 else pos.entry / (1 - f)), True
        nxt = ck["i1"] + 1
        if nxt >= n:
            break
        if pos is not None:
            pos.bars += 1
            if pos.max_bars and pos.bars >= pos.max_bars:
                close(nxt, E.exit_open(b, nxt, pos.dir), "time")
        if k < warm:
            continue
        c.position = pos
        out = sig(P, c, k)
        if out is None:
            continue
        if isinstance(out, type) and out in (Close,):
            out = Close()
        if isinstance(out, Close):
            if pos is not None:
                close(nxt, E.exit_open(b, nxt, pos.dir), out.why or "signal")
            continue
        if not isinstance(out, Order):
            raise TypeError(f"signal() returned {out!r}; return Buy(...), Sell(...), Close() or None")
        if pos is not None:
            if pos.dir == out.d:
                continue                                      # already in that direction
            close(nxt, E.exit_open(b, nxt, pos.dir), "reverse")
        if (out.d > 0 and not longs) or (out.d < 0 and not shorts):
            continue
        if t[nxt] - t[ck["i1"]] > max_gap or blocked(t[nxt]):
            continue                                          # market closed in between / outside the dates / news
        pos = open_(out, nxt)
    if pos is not None:
        close(n - 1, E.exit_close(b, n - 1, pos.dir), "end of data")
    return {"trades": trades}
