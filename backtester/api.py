"""Everything a strategy file needs.

    from backtester import api as bt          # then bt.p(...), bt.Buy(...), bt.candles(...)
    from backtester.api import *              # or everything without the bt. prefix

Simple mode (most strategies): see strategies/_template_simple.py   -> signal(P, c, i) returns Buy / Sell / Close / None
Full mode (complete control):  see strategies/_template_full.py     -> run(P, data) returns {"trades": [...]}
"""
from .engine import (  # noqa: F401
    DAY, HOUR, MIN, NO_NEWS, RISK, SIDES, TIMEZONES,
    aggregate, atr_wilder, candles, day_str, ema_first, ema_sma, entry_price, eu_offset, exit_close, exit_open,
    first_index_at, hhmm_min, is_crypto, iso, load, local, market_info, mk_trade, ms, ny, ny_offset, p, rsi_wilder,
    scan_exit, sma, tz_offset, with_fee,
)
from .simple import Buy, Candles, Close, Position, Sell  # noqa: F401

ema = ema_first              # ema(list_of_values, n)
rsi = rsi_wilder             # rsi(closes, n)
atr = atr_wilder             # atr(candles, n)   (candles = the list from candles(data, minutes))


def trade(t_in, t_out, direction, entry, exit, why="", R=None, frac=None, size=1.0):
    """One finished trade for full mode. t_in / t_out = UTC ms, direction = 1 long / -1 short, entry / exit = fill
    prices after costs (use entry_price / exit_open / scan_exit), R = result in units of the risk (or None),
    frac = change of the account (e.g. 0.01 = +1%). Without frac it is size x the price move."""
    ret = (exit / entry - 1) * direction
    return mk_trade(t_in, t_out, direction, entry, exit, why, ret, R, ret * size if frac is None else frac)


def blocked(P, t):
    """True when no new trade may open at time t (outside the chosen dates, or a news filter). Check it before entries."""
    return P.get("_blocked", NO_NEWS)(t)


def crossed_above(a, b, i):
    """a crossed above b at index i. a / b are lists (or a number for b)."""
    a0, a1 = a[i - 1], a[i]
    b0, b1 = (b[i - 1], b[i]) if isinstance(b, (list, tuple)) else (b, b)
    return None not in (a0, a1, b0, b1) and a0 <= b0 and a1 > b1


def crossed_below(a, b, i):
    a0, a1 = a[i - 1], a[i]
    b0, b1 = (b[i - 1], b[i]) if isinstance(b, (list, tuple)) else (b, b)
    return None not in (a0, a1, b0, b1) and a0 >= b0 and a1 < b1


# None-safe comparisons (an indicator is None until it has enough history; then the rule is simply not met)
def gt(a, b):
    return a is not None and b is not None and a > b


def lt(a, b):
    return a is not None and b is not None and a < b


def cross_up(a0, a1, b0, b1):
    """a crossed above b between the previous candle (a0, b0) and this one (a1, b1)."""
    return None not in (a0, a1, b0, b1) and a0 <= b0 and a1 > b1


def cross_down(a0, a1, b0, b1):
    return None not in (a0, a1, b0, b1) and a0 >= b0 and a1 < b1


def hhmm(s):
    """'09:30' -> 570 (minutes after midnight)."""
    h, m = str(s).strip().split(":")
    return int(h) * 60 + int(m)


def in_window(minute, start, end):
    """minute (of day) is after start and up to end ('HH:MM'; a window like 22:00-02:00 wraps midnight)."""
    a, b = hhmm(start), hhmm(end)
    return a < minute <= b if a <= b else (minute > a or minute <= b)


def time_reached(entry_time, c, i, at, tz="New York"):
    """True once the clock time `at` ('HH:MM') has come at least once since entry_time, by the close of candle i."""
    m = hhmm(at)
    d_in, m_in, _ = local(entry_time, tz)
    first = (d_in, m) if m_in < m else (d_in + 1, m)
    d_now, m_now, _ = local(c.time[i] + c.tf * MIN, tz)
    return (d_now, m_now) >= first
