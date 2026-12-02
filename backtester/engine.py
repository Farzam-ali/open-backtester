"""Open Backtester engine. Standard library only (Python 3.9+), runs the same on Windows, macOS and Linux.

Conventions shared by every strategy:
  * Signals are decided on CLOSED candles built from MID prices.
  * Orders fill at the next 1-minute open: buys pay the ASK, sells get the BID; exits use the other side of the quote,
    so the spread is always paid. Data with one price per candle (exchange trades) pays the fee + slippage per side
    from data/markets.json instead.
  * Stops have priority when a stop and a target are hit in the same minute; a gap through a stop fills at the open.
  * Each trade gets frac = the change of the account it causes (sizing is part of the strategy's settings).

Strategies are plain Python files in the strategies/ folder (see strategies/README.md). They are loaded when the
backtester starts and re-loaded whenever a file changes, so edits show up on the next run without a restart.
"""
import array
import csv
import gzip
import importlib.util
import itertools
import json
import math
import os
import random
import re
import sys
import threading
import traceback
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HIST = os.path.abspath(os.environ.get("OB_DATA") or os.path.join(ROOT, "data"))               # price files
STRAT_DIR = os.path.abspath(os.environ.get("OB_STRATEGIES") or os.path.join(ROOT, "strategies"))
MIN = 60_000
HOUR = 3_600_000
DAY = 86_400_000

# ═══════════════════════════════════════════════════════════════
# Time: New York / Europe clocks without zoneinfo (works on Windows without the tzdata package)
# US rule since 2007: 2nd Sunday of March -> 1st Sunday of November
# ═══════════════════════════════════════════════════════════════
_dst = {}


def _sunday(y, m, n):
    d = datetime(y, m, 1, tzinfo=timezone.utc)
    first = (6 - d.weekday()) % 7 + 1          # day of month of the first Sunday
    return first + 7 * (n - 1)


def ny_offset(t):
    y = datetime.fromtimestamp(t / 1000, timezone.utc).year
    if y not in _dst:
        a = int(datetime(y, 3, _sunday(y, 3, 2), 7, tzinfo=timezone.utc).timestamp() * 1000)
        b = int(datetime(y, 11, _sunday(y, 11, 1), 6, tzinfo=timezone.utc).timestamp() * 1000)
        _dst[y] = (a, b)
    a, b = _dst[y]
    return -4 * HOUR if a <= t < b else -5 * HOUR


def _last_sunday(y, m):
    d = datetime(y, m, 31, tzinfo=timezone.utc)
    return 31 - (d.weekday() + 1) % 7


_eu = {}


def eu_offset(t, base_h):
    """UK / central Europe: summer time from the last Sunday of March to the last Sunday of October, 01:00 UTC."""
    y = datetime.fromtimestamp(t / 1000, timezone.utc).year
    if y not in _eu:
        a = int(datetime(y, 3, _last_sunday(y, 3), 1, tzinfo=timezone.utc).timestamp() * 1000)
        b = int(datetime(y, 10, _last_sunday(y, 10), 1, tzinfo=timezone.utc).timestamp() * 1000)
        _eu[y] = (a, b)
    a, b = _eu[y]
    return (base_h + (1 if a <= t < b else 0)) * HOUR


TIMEZONES = ["New York", "London", "Frankfurt", "Tokyo", "Hong Kong", "Sydney", "UTC"]


def tz_offset(t, tz):
    """Milliseconds to add to a UTC time to get the local clock time in one of TIMEZONES."""
    if tz == "New York":
        return ny_offset(t)
    if tz == "London":
        return eu_offset(t, 0)
    if tz == "Frankfurt":
        return eu_offset(t, 1)
    if tz == "Tokyo":
        return 9 * HOUR
    if tz == "Hong Kong":
        return 8 * HOUR
    if tz == "Sydney":                      # summer time first Sunday of October -> first Sunday of April (approx. at 16:00 UTC)
        y = datetime.fromtimestamp(t / 1000, timezone.utc).year
        a = int(datetime(y, 4, _sunday(y, 4, 1), 16, tzinfo=timezone.utc).timestamp() * 1000) - DAY
        b = int(datetime(y, 10, _sunday(y, 10, 1), 16, tzinfo=timezone.utc).timestamp() * 1000) - DAY
        return (10 if a <= t < b else 11) * HOUR
    return 0


def local(t, tz="New York"):
    """-> (day number, minute of day, weekday 0=Mon) of UTC time t (ms) on the clock of time zone tz."""
    loc = t + tz_offset(t, tz)
    d = loc // DAY
    return d, (loc % DAY) // MIN, (d + 3) % 7


def hhmm_min(x):
    x = int(x)
    return x // 100 * 60 + x % 100


def base_sym(sym):
    """Strip a data-source prefix: DK_GOLD (Dukascopy) -> GOLD, BINANCE_BTCUSDT -> BTCUSDT."""
    for pre in ("DK_", "BINANCESPOT_", "BINANCE_", "BYBITSPOT_", "BYBIT_"):
        if sym.startswith(pre):
            return sym[len(pre):]
    return sym


def is_crypto(sym):
    """24/7 market? data/markets.json "crypto": true decides; otherwise guessed from the name."""
    xi = market_info().get(sym) or {}
    if "crypto" in xi:
        return bool(xi["crypto"])
    s = base_sym(sym).upper()
    return s.endswith(("USDT", "USDC", "BUSD")) or s[:3] in ("BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "DOG")


def ny(t):
    """-> (day number, minute of day, weekday 0=Mon) in New York."""
    loc = t + ny_offset(t)
    d = loc // DAY
    return d, (loc % DAY) // MIN, (d + 3) % 7


def day_str(day_number):
    return datetime.fromtimestamp(day_number * 86400, timezone.utc).strftime("%Y-%m-%d")


def ms(date_str):
    return int(datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def iso(t):
    return datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


# ═══════════════════════════════════════════════════════════════
# Data: data/<MARKET>_<res>.csv(.gz), res = 1m (1-minute candles; also 1h / 1d)
#   bid/ask:   time_utc_ms,bid_o,bid_h,bid_l,bid_c,ask_o,ask_h,ask_l,ask_c,volume
#   one price: time,open,high,low,close[,volume]   time = UTC ms, UTC seconds or "YYYY-MM-DD HH:MM[:SS]" (UTC)
# ═══════════════════════════════════════════════════════════════
_cache = {}
_lock = threading.Lock()
COLS = ("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac", "v")
DATA_RE = re.compile(r"^(.+)_(\d+[mhdw])\.csv(\.gz)?$")


def _data_files():
    out = {}
    if os.path.isdir(HIST):
        for f in sorted(os.listdir(HIST)):
            m = DATA_RE.match(f)
            if m:
                out[(m.group(1), m.group(2))] = os.path.join(HIST, f)
    return out


def available():
    """{market: [resolutions]} of the files in the data folder."""
    out = {}
    for (sym, res) in _data_files():
        out.setdefault(sym, []).append(res)
    return out


def _open_text(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", newline="", encoding="utf-8")
    return open(path, newline="", encoding="utf-8-sig")


def _parse_time(s):
    s = s.strip()
    if s.lstrip("-").isdigit():
        v = int(s)
        return v * 1000 if abs(v) < 10 ** 11 else v           # seconds -> ms
    s = s.replace("T", " ").rstrip("Z")
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%d.%m.%Y %H:%M:%S.%f",
              "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return int(datetime.strptime(s[:26], f).replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            continue
    if "." in s and s.replace(".", "", 1).isdigit():
        return int(float(s) * (1000 if float(s) < 1e11 else 1))
    raise ValueError("unreadable time: %r" % s[:40])


def load(sym, res="1m"):
    """Bars as arrays: t (ms) + bid/ask o/h/l/c + v + mid o/h/l/c, fee, funding. Cached until the file changes."""
    path = _data_files().get((sym, res))
    if not path:
        raise ValueError(f"No data file {sym}_{res}.csv(.gz) in {HIST} - see data/README.md")
    st = os.stat(path)
    key = (sym, res)
    with _lock:
        hit = _cache.get(key)
        if hit and hit["_stamp"] == (path, st.st_size, st.st_mtime):
            return hit
        ts = array.array("q")
        cols = [array.array("d") for _ in COLS]
        ordered, last, bad = True, None, 0
        with _open_text(path) as f:
            r = csv.reader(f)
            first = next(r, [])
            head = [h.strip().lower() for h in first]
            if head and (head[0][:1].isdigit() or head[0][:1] == "-"):     # no header row: the first line is data
                rows, two = itertools.chain([first], r), len(first) >= 9
            else:
                rows, two = r, len(head) >= 9 and "bid" in head[1]
            for x in rows:
                try:
                    tt = _parse_time(x[0])
                    if two:
                        vals = [float(v) for v in x[1:10]] if len(x) >= 10 else [float(v) for v in x[1:9]] + [0.0]
                    else:
                        o, h, l, c = (float(v) for v in x[1:5])
                        vol = float(x[5]) if len(x) > 5 and x[5].strip() else 0.0
                        vals = [o, h, l, c, o, h, l, c, vol]
                except (ValueError, IndexError):
                    bad += 1
                    continue
                if vals[3] <= 0 or (res != "1m" and vals[7] < vals[3]):    # (1m: keep the odd crossed quote)
                    continue
                if last is not None and tt <= last:
                    ordered = False
                last = tt
                ts.append(tt)
                for j in range(9):
                    cols[j].append(vals[j])
        if not ts:
            raise ValueError(f"{os.path.basename(path)}: no readable rows - see data/README.md for the format")
        if not ordered:                                   # sort and drop duplicate times (keep the last)
            pos = {}
            for j, tt in enumerate(ts):
                pos[tt] = j
            order = [pos[tt] for tt in sorted(pos)]
            ts = array.array("q", (ts[j] for j in order))
            cols = [array.array("d", (c[j] for j in order)) for c in cols]
        b = {"t": ts}
        for j, c in enumerate(COLS):
            b[c] = cols[j]
        for k in "ohlc":
            b["m" + k] = array.array("d", ((x + y) / 2 for x, y in zip(b["b" + k], b["a" + k])))
        b["n"] = len(ts)
        b["sym"] = sym
        b["two_sided"] = two
        xi = market_info().get(sym) or {}
        b["fee"] = (float(xi.get("fee_pct", 0)) + float(xi.get("slippage_pct", 0))) / 100
        b["funding"] = load_funding(xi.get("funding_file"))
        b["_stamp"] = (path, st.st_size, st.st_mtime)
        for k2 in [k for k in _cache if k[0] == sym and k[1] != res and len(k) > 2]:   # derived candles of an old copy
            _cache.pop(k2, None)
        _cache[key] = b
        return b


def market_info():
    """data/markets.json: per market {"description", "fee_pct", "slippage_pct" (per side, in %), "funding_file", "crypto"}."""
    try:
        with open(os.path.join(HIST, "markets.json"), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


exchange_info = market_info          # old name


def load_funding(name):
    if not name:
        return None
    try:
        tt, rr = array.array("q"), array.array("d")
        with open(os.path.join(HIST, os.path.basename(name)), newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            next(r)
            for x in r:
                tt.append(int(x[0]))
                rr.append(float(x[1]))
        return (tt, rr) if len(tt) else None
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def funding_sum(fund, t_in, t_out):
    """Sum of funding rates charged at funding times in (t_in, t_out]."""
    import bisect
    tt, rr = fund
    a = bisect.bisect_right(tt, t_in)
    z = bisect.bisect_right(tt, t_out)
    return sum(rr[a:z])


def candles(b, minutes):
    """N-minute MID candles from 1-minute bars (UTC-aligned buckets). Each: t (start), o,h,l,c,v, i0, i1 (1m indices)."""
    key = (b["sym"], "c", minutes)
    with _lock:
        if key in _cache:
            return _cache[key]
    t, mo, mh, ml, mc, v = b["t"], b["mo"], b["mh"], b["ml"], b["mc"], b["v"]
    step = minutes * MIN
    out = []
    cur = None
    for i in range(b["n"]):
        k = t[i] // step
        if cur is None or k != cur["k"]:
            cur = {"k": k, "t": k * step, "o": mo[i], "h": mh[i], "l": ml[i], "c": mc[i], "v": v[i], "i0": i, "i1": i}
            out.append(cur)
        else:
            if mh[i] > cur["h"]:
                cur["h"] = mh[i]
            if ml[i] < cur["l"]:
                cur["l"] = ml[i]
            cur["c"] = mc[i]
            cur["v"] += v[i]
            cur["i1"] = i
    with _lock:
        _cache[key] = out
    return out




# ═══════════════════════════════════════════════════════════════
# Indicators
# ═══════════════════════════════════════════════════════════════

def ema_first(vals, n):
    """EMA seeded with the first value (pandas ewm adjust=False)."""
    k, out, e = 2 / (n + 1), [], None
    for x in vals:
        e = x if e is None else x * k + e * (1 - k)
        out.append(e)
    return out


def ema_sma(vals, n):
    """EMA seeded with the SMA of the first n values (TradingView / the dashboard)."""
    k, out, e = 2 / (n + 1), [], None
    for i, x in enumerate(vals):
        if i < n - 1:
            out.append(None)
            continue
        e = sum(vals[:n]) / n if e is None else x * k + e * (1 - k)
        out.append(e)
    return out


def rsi_wilder(closes, p):
    out = [None] * len(closes)
    if len(closes) <= p:
        return out
    g = l = 0.0
    for i in range(1, p + 1):
        d = closes[i] - closes[i - 1]
        g += max(d, 0)
        l += max(-d, 0)
    g, l = g / p, l / p
    out[p] = 100 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(p + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = (g * (p - 1) + max(d, 0)) / p
        l = (l * (p - 1) + max(-d, 0)) / p
        out[i] = 100 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def atr_wilder(cs, p):
    out = [None] * len(cs)
    trs = [cs[0]["h"] - cs[0]["l"]]
    for i in range(1, len(cs)):
        c, pc = cs[i], cs[i - 1]["c"]
        trs.append(max(c["h"] - c["l"], abs(c["h"] - pc), abs(c["l"] - pc)))
    if len(cs) <= p:
        return out
    a = sum(trs[1:p + 1]) / p
    out[p] = a
    for i in range(p + 1, len(cs)):
        a = (a * (p - 1) + trs[i]) / p
        out[i] = a
    return out


def sma(vals, n):
    out, s = [None] * len(vals), 0.0
    for i, x in enumerate(vals):
        s += x
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


# ═══════════════════════════════════════════════════════════════
# Execution on 1-minute bid/ask bars
# ═══════════════════════════════════════════════════════════════

def entry_price(b, i, d):
    """Buys pay the ask, sells get the bid; exchange data (one price) pays fee + slippage instead."""
    f = b.get("fee", 0.0)
    return b["ao"][i] * (1 + f) if d > 0 else b["bo"][i] * (1 - f)


def exit_open(b, i, d):
    return with_fee(b, b["bo"][i] if d > 0 else b["ao"][i], d)


def exit_close(b, i, d):
    return with_fee(b, b["bc"][i] if d > 0 else b["ac"][i], d)


def with_fee(b, px, d):
    """Exit price after fee + slippage (longs sell lower, shorts buy back higher)."""
    f = b.get("fee", 0.0)
    return px * (1 - f) if d > 0 else px * (1 + f)


def scan_exit(b, i, d, stop, target, last_i, deadline_t=None):
    """Walk 1-minute bars from i to last_i (inclusive). Returns (index, price, reason).
    stop / target may be None. deadline_t: exit at the open of the first minute at/after this time."""
    t = b["t"]
    if d > 0:
        lo, hi, op = b["bl"], b["bh"], b["bo"]
    else:
        lo, hi, op = b["al"], b["ah"], b["ao"]
    for k in range(i, last_i + 1):
        if deadline_t is not None and t[k] >= deadline_t and k > i:
            return k, with_fee(b, op[k], d), "time"
        if stop is not None:
            if d > 0 and lo[k] <= stop:
                return k, with_fee(b, min(stop, op[k]), d), "stop"
            if d < 0 and hi[k] >= stop:
                return k, with_fee(b, max(stop, op[k]), d), "stop"
        if target is not None:
            if d > 0 and hi[k] >= target:
                return k, with_fee(b, target, d), "target"
            if d < 0 and lo[k] <= target:
                return k, with_fee(b, target, d), "target"
    return None


def first_index_at(b, t_ms, start=0):
    t = b["t"]
    lo, hi = start, b["n"]
    while lo < hi:
        m = (lo + hi) // 2
        if t[m] < t_ms:
            lo = m + 1
        else:
            hi = m
    return lo


# ═══════════════════════════════════════════════════════════════


def aggregate(b, minutes):
    """Bigger bid/ask candles (UTC-aligned) from 1-minute or 1-hour bars."""
    key = (b["sym"], "agg", b["n"], minutes)
    with _lock:
        if key in _cache:
            return _cache[key]
    step = minutes * MIN
    t = b["t"]
    out = {"t": array.array("q")}
    for c in COLS + ("mo", "mh", "ml", "mc"):
        out[c] = array.array("d")
    cur = None
    for i in range(b["n"]):
        k = t[i] // step
        if k != cur:
            cur = k
            out["t"].append(k * step)
            for x in ("o", "h", "l", "c"):
                for p in ("b", "a", "m"):
                    out[p + x].append(b[p + x][i])
            out["v"].append(b["v"][i])
        else:
            for p in ("b", "a", "m"):
                out[p + "h"][-1] = max(out[p + "h"][-1], b[p + "h"][i])
                out[p + "l"][-1] = min(out[p + "l"][-1], b[p + "l"][i])
                out[p + "c"][-1] = b[p + "c"][i]
            out["v"][-1] += b["v"][i]
    out["n"] = len(out["t"])
    out["sym"] = b["sym"]
    out["fee"] = b.get("fee", 0.0)
    out["funding"] = b.get("funding")
    with _lock:
        _cache[key] = out
    return out


# ═══════════════════════════════════════════════════════════════
# Strategy settings and the strategy loader
# ═══════════════════════════════════════════════════════════════

def p(key, label, default, kind=None, **kw):
    """One setting, shown as a form field on the page.
    kind: "number" (the default for numbers; min=, max=, step=), "bool" (a checkbox), "select" (give options=[...]),
    "text". group="..." puts it in a collapsible group. Example: p("ema", "EMA length", 20, min=2, max=500)."""
    if kind is None:
        kind = ("bool" if isinstance(default, bool) else "select" if "options" in kw
                else "text" if isinstance(default, str) else "number")
    d = {"key": key, "label": label, "default": default, "kind": kind}
    d.update(kw)
    return d


SIDES = [p("longs", "Take longs / buys", True, "bool", group="Direction"), p("shorts", "Take shorts / sells", True, "bool", group="Direction")]
RISK = p("risk", "Risk per trade % (of the account, at the stop)", 1.0, min=0.05, max=10, step=0.05, group="Size")

STRATEGIES = {}          # id (file name) -> spec; filled by load_strategies()
LOAD_ERRORS = []         # files that failed to load: [{"file", "error"}]
_strat_lock = threading.RLock()
_strat_files = {}        # path -> (mtime, size, id or None, error or None)
ID_RE = re.compile(r"^[A-Za-z0-9_]{1,60}$")


class StrategyError(Exception):
    """A strategy file raised an error; the message points at the file and line."""


def _short_tb(e, path=None):
    """'file.py line 12: NameError: ...' for the deepest frame inside the strategies folder."""
    frames = traceback.extract_tb(e.__traceback__)
    home = os.path.normcase(STRAT_DIR)
    mine = [f for f in frames if os.path.normcase(os.path.abspath(f.filename)).startswith(home)]
    f = mine[-1] if mine else (frames[-1] if frames else None)
    where = f"{os.path.basename(f.filename)} line {f.lineno}" if f else os.path.basename(path or "?")
    if isinstance(e, SyntaxError) and e.filename:
        where = f"{os.path.basename(e.filename)} line {e.lineno}"
    return f"{where}: {type(e).__name__}: {e}"


def _check_params(params):
    seen = set()
    for x in params:
        if not isinstance(x, dict) or "key" not in x or "kind" not in x:
            raise ValueError("every entry of params must be made with p(...)")
        if x["key"] in seen:
            raise ValueError(f"setting {x['key']!r} is listed twice")
        if not ID_RE.match(str(x["key"])):
            raise ValueError(f"setting name {x['key']!r}: use letters, digits and _ only")
        seen.add(x["key"])
        if x["kind"] == "select" and str(x["default"]) not in [str(o) for o in x.get("options", [])]:
            raise ValueError(f"setting {x['key']!r}: the default {x['default']!r} is not one of its options")


def _load_file(path):
    sid = os.path.splitext(os.path.basename(path))[0]
    if not ID_RE.match(sid):
        raise ValueError("file names may only use letters, digits and _ (it becomes the strategy's id)")
    modname = "ob_strategy_" + sid
    spec_ = importlib.util.spec_from_file_location(modname, path)
    mod = importlib.util.module_from_spec(spec_)
    sys.modules[modname] = mod
    try:
        spec_.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(modname, None)
        raise
    S = getattr(mod, "STRATEGY", None)
    if not isinstance(S, dict):
        raise ValueError("the file needs a STRATEGY = {...} dictionary (see strategies/_template_simple.py)")
    run_fn, sig_fn = getattr(mod, "run", None), getattr(mod, "signal", None)
    if not callable(run_fn) and not callable(sig_fn):
        raise ValueError("the file needs a signal(P, c, i) function (simple mode) or a run(P, data) function (full mode)")
    params = list(S.get("params") or [])
    mode = "full" if callable(run_fn) else "simple"
    if mode == "simple":                                  # simple mode always sizes by risk and can be one-sided
        keys = {x.get("key") for x in params if isinstance(x, dict)}
        if "risk" not in keys:
            params.append(RISK)
        params += [x for x in SIDES if x["key"] not in keys]
    _check_params(params)
    res = str(S.get("data") or S.get("res") or "1m")
    return sid, {"id": sid, "name": str(S.get("name") or sid), "about": str(S.get("about") or ""), "params": params,
                 "res": res, "markets": S.get("markets"), "mode": mode, "fn": run_fn if mode == "full" else sig_fn,
                 "module": mod, "spec": S, "file": os.path.basename(path)}


def load_strategies():
    """(Re)load strategies/*.py. Files starting with _ or . are skipped (templates, helpers). Cheap when nothing changed:
    only new or edited files are imported again; a file with an error is listed in LOAD_ERRORS and skipped."""
    global _loaded_once
    with _strat_lock:
        files = {}
        if os.path.isdir(STRAT_DIR):
            for f in os.listdir(STRAT_DIR):
                if f.endswith(".py") and not f.startswith(("_", ".")):
                    path = os.path.join(STRAT_DIR, f)
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    files[path] = (st.st_mtime, st.st_size)
        if _loaded_once and files == {k: v[:2] for k, v in _strat_files.items()}:
            return STRATEGIES
        for d in (ROOT, STRAT_DIR):                          # strategies can import backtester.api and their own _helpers.py
            if d not in sys.path:
                sys.path.insert(0, d)
        new, errors = {}, []
        for path in sorted(files):
            old = _strat_files.get(path)
            if old and old[:2] == files[path]:
                if old[2] and old[2] in STRATEGIES and old[2] not in new:
                    new[old[2]] = STRATEGIES[old[2]]
                    continue
                if old[3]:
                    errors.append(old[3])
                    continue
            try:
                sid, spec = _load_file(path)
                if sid in new:
                    raise ValueError(f"two strategies are called {sid}")
                new[sid] = spec
                _strat_files[path] = files[path] + (sid, None)
            except (Exception, SystemExit) as e:   # noqa: BLE001  a broken file must not stop the others (or the app)
                err = {"file": os.path.basename(path), "error": _short_tb(e, path)}
                errors.append(err)
                _strat_files[path] = files[path] + (None, err)
        for path in [x for x in _strat_files if x not in files]:
            _strat_files.pop(path, None)
        STRATEGIES.clear()
        STRATEGIES.update(dict(sorted(new.items(), key=lambda kv: kv[1]["name"].lower())))
        LOAD_ERRORS[:] = errors
        _loaded_once = True
        return STRATEGIES


_loaded_once = False


def markets_for(sid):
    """Markets this strategy may use: every data file of its resolution, narrowed by STRATEGY["markets"] if given
    (names or patterns like "BINANCE_*")."""
    import fnmatch
    S = STRATEGIES[sid]
    have = available()
    pats = S.get("markets")
    out = []
    for m in sorted(have):
        if pats and not any(fnmatch.fnmatch(m.upper(), str(x).upper()) for x in pats):
            continue
        out.append(m)
    return out


def defaults(sid):
    return {x["key"]: x["default"] for x in STRATEGIES[sid]["params"]}


def clean(sid, raw):
    P = defaults(sid)
    for x in STRATEGIES[sid]["params"]:
        k = x["key"]
        if k not in raw:
            continue
        v = raw[k]
        if x["kind"] == "bool":
            P[k] = bool(v)
        elif x["kind"] == "number":
            v = float(v)
            if "min" in x:
                v = max(x["min"], v)
            if "max" in x:
                v = min(x["max"], v)
            P[k] = v
        elif x["kind"] == "select":
            opts = x["options"]
            P[k] = next((o for o in opts if str(o) == str(v)), x["default"])
        else:
            P[k] = str(v)[:40]
    return P


# ═══════════════════════════════════════════════════════════════
# Results: account curve, statistics, luck test
# ═══════════════════════════════════════════════════════════════

def mk_trade(t_in, t_out, d, e, x, why, ret, R, frac):
    return {"t_in": t_in, "t_out": t_out, "dir": d, "entry": e, "exit": x, "why": why, "ret": ret, "R": R, "frac": frac}



# ═══════════════════════════════════════════════════════════════
# News filter (US: NFP, CPI, PPI, FOMC + your own events in data/news_custom.csv)
# ═══════════════════════════════════════════════════════════════
NO_NEWS = lambda t: False                                   # noqa: E731
NEWS_FILE = os.path.join(HERE, "news_us.json")


def news_events():
    """{name: [utc_ms, ...]} from backtester/news_us.json and data/news_custom.csv (date,time,name; New York time)."""
    ev = {}
    try:
        with open(NEWS_FILE, encoding="utf-8") as f:
            for name, lst in json.load(f)["events"].items():
                ev[name] = [ny_ms(x) for x in lst]
    except (OSError, ValueError, KeyError):
        pass
    try:
        with open(os.path.join(HIST, "news_custom.csv"), newline="", encoding="utf-8-sig") as f:
            for row in csv.reader(f):
                if not row or not row[0][:1].isdigit():
                    continue
                tm = (row[1].strip() if len(row) > 1 and row[1].strip() else "08:30")
                ev.setdefault("Custom", []).append(ny_ms(row[0].strip() + " " + tm))
    except (OSError, ValueError):
        pass
    return ev


def ny_ms(s):
    """'YYYY-MM-DD HH:MM' New York time -> UTC ms."""
    d = datetime.strptime(s[:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    t = int(d.timestamp() * 1000) + 5 * HOUR
    return t - HOUR if ny_offset(t - HOUR) == -4 * HOUR else t


def news_filter(cfg):
    """-> (blocked(t) function, description, events used)."""
    import bisect
    ev = news_events()
    names = [n for n in ("NFP", "CPI", "PPI", "FOMC", "Custom") if cfg.get(n.lower()) and n in ev]
    times = sorted(t for n in names for t in ev[n])
    inverse = cfg.get("mode") == "only news days"
    if cfg.get("scope") == "around the release":
        before, after = float(cfg.get("before", 30)) * MIN, float(cfg.get("after", 60)) * MIN

        def hit(t):
            j = bisect.bisect_left(times, t - after)
            return j < len(times) and times[j] <= t + before
    else:
        days = {ny(x)[0] for x in times}

        def hit(t):
            return ny(t)[0] in days
    blocked = (lambda t: not hit(t)) if inverse else hit
    return blocked, names, times


def run(sid, market, raw, date_from=None, date_to=None, start_balance=10000.0, prop=None, news=None):
    if news and news.get("mode") in ("skip news days", "only news days"):
        blocked, names, times = news_filter(news)
        base = run(sid, market, raw, date_from, date_to, start_balance, None, None)
        P2 = dict(raw or {})
        P2["_blocked"] = blocked
        res = run(sid, market, P2, date_from, date_to, start_balance, prop, None)
        bs = base["stats"]
        res["news"] = {"settings": news, "events": names, "covered": [iso(times[0])[:10], iso(times[-1])[:10]] if times else None,
                       "without": {k: bs.get(k) for k in ("trades", "total_return_pct", "max_dd_pct", "win_rate", "profit_factor", "cagr_pct")}}
        res["params"].pop("_blocked", None)
        return res
    load_strategies()
    if sid not in STRATEGIES:
        raise ValueError(f"unknown strategy {sid!r} (is its file in {STRAT_DIR}? see the strategy errors on the page)")
    S = STRATEGIES[sid]
    if market not in markets_for(sid):
        raise ValueError(f"{market} is not available for this strategy")
    P = clean(sid, raw)
    if raw and callable(raw.get("_blocked")):
        P["_blocked"] = raw["_blocked"]
    lo = ms(date_from) if date_from else 0
    hi = ms(date_to) + DAY if date_to else 1 << 62
    if date_from or date_to:
        # No entries outside the chosen dates. The strategy still reads the earlier data (indicators warm up),
        # and the balance, day limits and kill switch start on the From date.
        outside = lambda t: t < lo or t >= hi             # noqa: E731
        prev = P.get("_blocked")
        P["_blocked"] = (lambda t: outside(t) or prev(t)) if prev else outside
    b = load(market, S["res"])
    try:
        if S["mode"] == "simple":
            from . import simple
            out = simple.run_simple(S, P, b)
        else:
            out = S["fn"](P, b)
    except Exception as e:  # noqa: BLE001
        raise StrategyError(_short_tb(e)) from e
    if isinstance(out, list):
        out = {"trades": out}
    if not isinstance(out, dict) or not isinstance(out.get("trades"), list):
        raise StrategyError(f"{S['file']}: run() must return {{'trades': [...]}} (a list of trades made with trade(...))")
    for x in out["trades"]:
        miss = [k for k in ("t_in", "t_out", "dir", "entry", "exit", "frac") if k not in x]
        if miss:
            raise StrategyError(f"{S['file']}: a trade is missing {', '.join(miss)} - make trades with trade(...)")
        x.setdefault("why", "")
        x.setdefault("R", None)
        x.setdefault("ret", (x["exit"] / x["entry"] - 1) * x["dir"] if x["entry"] else 0.0)
    out["trades"].sort(key=lambda x: x["t_in"])
    trades = [x for x in out["trades"] if lo <= x["t_in"] < hi]
    if b.get("funding"):                                  # perpetual futures: longs pay / shorts receive the funding rate
        for x in trades:
            f = funding_sum(b["funding"], x["t_in"], x["t_out"]) * x["dir"]
            raw = (x["exit"] / x["entry"] - 1) * x["dir"]
            if f and abs(raw) > 1e-12:
                k = x["frac"] / raw
                x["frac"] -= k * f
                if x["R"] is not None:
                    x["R"] -= f * x["R"] / raw
            x["ret"] -= f
            x["funding"] = f
    res = summarize(trades, b, lo, hi, start_balance, P)
    # Kill switch: say so when the strategy stopped trading long before the data (or the chosen period) ends
    if trades and P.get("kill", 0) > 0 and b.get("n"):
        end_t = min(hi, b["t"][b["n"] - 1])
        last = max(x["t_out"] for x in trades)
        if end_t - last > 30 * DAY:
            res["stopped_early"] = {"last_trade": iso(last)[:10], "data_end": iso(end_t)[:10], "kill_pct": P["kill"]}
    if isinstance(res.get("params"), dict):
        res["params"].pop("_blocked", None)
    if prop:
        add_mae(trades, b)
        res["prop"] = prop_test(trades, prop)
    return res


# ═══════════════════════════════════════════════════════════════
# Prop firm challenge test
# ═══════════════════════════════════════════════════════════════
PROP_DEFAULTS = {"account": 100000.0, "mult": 1.0, "target1": 10.0, "target2": 5.0, "daily": 5.0, "max": 10.0,
                 "max_type": "static", "min_days": 4, "max_days": 0, "reset": "Prague (midnight)", "starts": "every week",
                 "daily_base": "day start balance"}


def add_mae(trades, b):
    """Worst point of each trade (mid prices, 1-minute / bar lows and highs) as a change of the account, and when."""
    ks = [x["frac"] / ((x["exit"] / x["entry"] - 1) * x["dir"]) for x in trades if abs(x["exit"] / x["entry"] - 1) > 1e-7]
    kmed = sorted(ks)[len(ks) // 2] if ks else 0.0
    ml, mh, t = b["ml"], b["mh"], b["t"]
    for x in trades:
        raw = (x["exit"] / x["entry"] - 1) * x["dir"]
        k = x["frac"] / raw if abs(raw) > 1e-7 else kmed          # account change per 1.0 price move (exposure)
        i0 = first_index_at(b, x["t_in"])
        i1 = max(i0, min(b["n"] - 1, first_index_at(b, x["t_out"] + 1) - 1))
        if x["dir"] > 0:
            j = min(range(i0, i1 + 1), key=lambda i: ml[i])
            adv = ml[j] / x["entry"] - 1
        else:
            j = max(range(i0, i1 + 1), key=lambda i: mh[i])
            adv = 1 - mh[j] / x["entry"]
        x["mae_frac"] = min(0.0, k * adv, x["frac"])
        x["mae_t"] = t[j]


def prop_reset_key(t, mode):
    if mode.startswith("Prague"):
        return (t + eu_offset(t, 1)) // DAY
    if mode.startswith("New York"):
        return (t + ny_offset(t) + 7 * HOUR) // DAY
    return t // DAY


def prop_phase(trades, j, C, target):
    """One challenge phase from trade j. -> (result, next trade index, trading days, calendar days, path)."""
    A, mult = C["account"], C["mult"]
    bal = hwm = A
    day, day_start = None, A
    tdays = set()
    t0 = trades[j]["t_in"]
    path = [[t0, A]]

    def floor():
        if C["max_type"] == "trailing":
            return min(hwm - A * C["max"] / 100, A)
        return A * (1 - C["max"] / 100)

    def roll(tt, eq_now):
        nonlocal day, day_start
        dk = prop_reset_key(tt, C["reset"])
        if dk != day:
            day = dk
            day_start = max(bal, eq_now) if C["daily_base"] == "higher of balance / equity" else bal

    while j < len(trades):
        x = trades[j]
        if C["max_days"] and x["t_in"] - t0 > C["max_days"] * DAY:
            return "time limit", j, len(tdays), (x["t_in"] - t0) / DAY, path
        roll(x["t_in"], bal)
        tdays.add(prop_reset_key(x["t_in"], C["reset"]))
        worst = bal + A * mult * x["mae_frac"]
        roll(x["mae_t"], bal)
        path.append([x["mae_t"], worst])
        if worst <= day_start - A * C["daily"] / 100:
            return "daily loss", j + 1, len(tdays), (x["mae_t"] - t0) / DAY, path
        if worst <= floor():
            return "max loss", j + 1, len(tdays), (x["mae_t"] - t0) / DAY, path
        new = bal + A * mult * x["frac"]
        roll(x["t_out"], bal)
        bal = new
        path.append([x["t_out"], bal])
        if bal <= day_start - A * C["daily"] / 100:
            return "daily loss", j + 1, len(tdays), (x["t_out"] - t0) / DAY, path
        if bal <= floor():
            return "max loss", j + 1, len(tdays), (x["t_out"] - t0) / DAY, path
        hwm = max(hwm, bal)
        j += 1
        if bal >= A * (1 + target / 100) and len(tdays) >= C["min_days"]:
            return "passed", j, len(tdays), (x["t_out"] - t0) / DAY, path
    return "unfinished", j, len(tdays), None, path


def prop_test(trades, raw):
    C = dict(PROP_DEFAULTS)
    for k, v in (raw or {}).items():
        if k in C:
            C[k] = type(PROP_DEFAULTS[k])(v) if not isinstance(PROP_DEFAULTS[k], str) else str(v)
    C["account"] = max(100.0, C["account"])
    if not trades:
        return {"settings": C, "attempts": [], "summary": None}
    # one attempt starting at the first trade of every week (or every trading day)
    starts, seen = [], set()
    for j, x in enumerate(trades):
        d = prop_reset_key(x["t_in"], C["reset"])
        key = (d + 3) // 7 if C["starts"] == "every week" else d
        if key not in seen:
            seen.add(key)
            starts.append(j)
    attempts = []
    for j in starts:
        r1, nj, td1, cd1, path1 = prop_phase(trades, j, C, C["target1"])
        a = {"start": iso(trades[j]["t_in"])[:10], "phase1": r1, "days1": td1, "cal1": cd1, "path": path1}
        if r1 == "passed" and C["target2"] > 0:
            if nj < len(trades):
                r2, _, td2, cd2, path2 = prop_phase(trades, nj, C, C["target2"])
            else:
                r2, td2, cd2, path2 = "unfinished", 0, None, []
            a.update(phase2=r2, days2=td2, cal2=cd2, path2=path2)
        a["result"] = (r1 if r1 != "passed" else ("passed" if C["target2"] <= 0 else a["phase2"] if a["phase2"] != "passed" else "passed"))
        a["failed_in"] = "phase 1" if r1 not in ("passed", "unfinished") else ("phase 2" if a.get("phase2") not in (None, "passed", "unfinished") else "")
        attempts.append(a)
    done = [a for a in attempts if a["result"] != "unfinished"]
    n = len(done)
    cnt = lambda key: sum(1 for a in done if a["result"] == key)
    p1 = [a for a in attempts if a["phase1"] != "unfinished"]
    passed = [a for a in done if a["result"] == "passed"]
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None
    summary = {"attempts": n, "unfinished": len(attempts) - n,
               "pass_rate": len(passed) / n if n else None,
               "phase1_pass_rate": sum(1 for a in p1 if a["phase1"] == "passed") / len(p1) if p1 else None,
               "fail_daily": cnt("daily loss") / n if n else None, "fail_max": cnt("max loss") / n if n else None,
               "fail_time": cnt("time limit") / n if n else None,
               "median_trading_days": med([a["days1"] + a.get("days2", 0) for a in passed]),
               "median_calendar_days": med([(a["cal1"] or 0) + (a.get("cal2") or 0) for a in passed])}
    # keep the paths small: only the first finished attempt keeps its full path (for the chart)
    ex = next((a for a in attempts if a["result"] != "unfinished"), attempts[0] if attempts else None)
    for a in attempts:
        if a is not ex:
            a.pop("path", None)
            a.pop("path2", None)
    return {"settings": C, "attempts": attempts, "summary": summary, "example": ex["start"] if ex else None}


def mark_to_market(trades, b, first_t, hi, start_balance):
    t, mc = b["t"], b["mc"]
    i0 = first_index_at(b, first_t)
    end_t = min(hi, t[-1] + 1)
    if trades:
        end_t = min(end_t, max(trades[-1]["t_out"] + 1, end_t))
    out, j, bal, last_day = [], 0, start_balance, None
    n = len(trades)
    for i in range(i0, b["n"]):
        if t[i] >= end_t:
            break
        dkey = t[i] // DAY
        if dkey == last_day:
            continue
        last_day = dkey
        ts = t[i]
        while j < n and trades[j]["t_out"] <= ts:
            bal = trades[j]["balance"]
            j += 1
        val = bal
        if j < n and trades[j]["t_in"] <= ts:
            x = trades[j]
            raw = (x["exit"] / x["entry"] - 1) * x["dir"]
            if abs(raw) > 1e-12:
                k = x["frac"] / raw
                val = bal * (1 + k * (mc[i] / x["entry"] - 1) * x["dir"])
        out.append([ts, val])
    while j < n:
        bal = trades[j]["balance"]
        out.append([trades[j]["t_out"], bal])
        j += 1
    if out and trades and out[-1][0] < trades[-1]["t_out"]:
        out.append([trades[-1]["t_out"], trades[-1]["balance"]])
    return out or [[first_t, start_balance]]


def summarize(trades, b, lo, hi, start_balance, P):
    bal = start_balance
    peak, mdd = bal, 0.0
    curve = []
    first_t = max(lo, b["t"][0])
    curve.append([first_t, bal])
    for x in trades:
        bal *= 1 + x["frac"]
        x["balance"] = bal
        peak = max(peak, bal)
        mdd = max(mdd, 1 - bal / peak)
        curve.append([x["t_out"], bal])
    # mark-to-market curve: once a day, the open trade is valued at the mid price (so long holds show their real dips)
    t = b["t"]
    mtm = mark_to_market(trades, b, first_t, hi, start_balance)
    peak = start_balance
    for _, v in mtm:
        peak = max(peak, v)
        mdd = max(mdd, 1 - v / peak)
    # buy & hold over the same period (mid prices)
    i0 = first_index_at(b, first_t)
    i1 = min(b["n"] - 1, max(i0, first_index_at(b, min(hi, t[-1] + 1)) - 1))
    bh = []
    if b["n"]:
        step = max(1, (i1 - i0) // 400)
        p0 = b["mc"][i0]
        bh = [[t[i], start_balance * b["mc"][i] / p0] for i in range(i0, i1 + 1, step)]
    n = len(trades)
    wins = [x for x in trades if x["frac"] > 0]
    losses = [x for x in trades if x["frac"] <= 0]
    gp = sum(x["frac"] for x in wins)
    gl = -sum(x["frac"] for x in losses)
    fr = [x["frac"] for x in trades]
    mean = sum(fr) / n if n else 0
    sdv = math.sqrt(sum((f - mean) ** 2 for f in fr) / (n - 1)) if n > 1 else 0
    span_days = max(1.0, ((trades[-1]["t_out"] if trades else first_t) - first_t) / DAY) if trades else 1.0
    yrs = span_days / 365.25
    streak = worst_streak = 0
    for f in fr:
        streak = streak + 1 if f <= 0 else 0
        worst_streak = max(worst_streak, streak)
    Rs = [x["R"] for x in trades if x["R"] is not None]
    # luck test: same trades, random direction (sign flips of each trade's result)
    luck = None
    if n >= 10:
        rnd = random.Random(7)
        tot = sum(fr)
        better = sum(1 for _ in range(2000) if sum(f * (1 if rnd.random() < 0.5 else -1) for f in fr) >= tot)
        luck = better / 2000
    months, years = {}, {}
    prev = start_balance
    for tt, v in mtm:
        mk = iso(tt)[:7]
        months.setdefault(mk, [prev, prev, 0])
        months[mk][1] = v
        prev = v
    for x in trades:
        mk = iso(x["t_out"])[:7]
        if mk in months:
            months[mk][2] += 1
    for mk, (a, z, c) in months.items():
        y = mk[:4]
        years.setdefault(y, [a, z, 0])
        years[y][1] = z
        years[y][2] += c
    side = {}
    for d, name in ((1, "long"), (-1, "short")):
        xs = [x for x in trades if x["dir"] == d]
        side[name] = {"trades": len(xs), "win": (sum(1 for x in xs if x["frac"] > 0) / len(xs)) if xs else None,
                      "return_pct": (math.prod(1 + x["frac"] for x in xs) - 1) * 100 if xs else 0.0}
    reasons = {}
    for x in trades:
        reasons[x["why"]] = reasons.get(x["why"], 0) + 1
    stats = {
        "trades": n, "per_month": n / max(span_days / 30.44, 1e-9) if trades else 0,
        "win_rate": len(wins) / n if n else None,
        "avg_win_pct": gp / len(wins) * 100 if wins else None,
        "avg_loss_pct": -gl / len(losses) * 100 if losses else None,
        "profit_factor": gp / gl if gl > 0 else None,
        "total_return_pct": (bal / start_balance - 1) * 100,
        "cagr_pct": ((bal / start_balance) ** (1 / yrs) - 1) * 100 if trades and yrs >= 0.25 and bal > 0 else None,
        "max_dd_pct": mdd * 100,
        "avg_trade_pct": mean * 100,
        "t_stat": mean / (sdv / math.sqrt(n)) if sdv > 0 else None,
        "avg_R": sum(Rs) / len(Rs) if Rs else None, "total_R": sum(Rs) if Rs else None,
        "best_pct": max(fr) * 100 if fr else None, "worst_pct": min(fr) * 100 if fr else None,
        "losing_streak": worst_streak, "luck_p": luck,
        "buy_hold_pct": (bh[-1][1] / start_balance - 1) * 100 if bh else None,
        "end_balance": bal, "start_balance": start_balance,
        "exits": reasons, "sides": side,
    }
    rows = [{"in": iso(x["t_in"]), "out": iso(x["t_out"]), "dir": "LONG" if x["dir"] > 0 else "SHORT",
             "entry": round(x["entry"], 5), "exit": round(x["exit"], 5), "why": x["why"],
             "move_pct": round(x["ret"] * 100, 3), "R": None if x["R"] is None else round(x["R"], 2),
             "pnl_pct": round(x["frac"] * 100, 3), "balance": round(x["balance"], 2)} for x in trades]
    return {"stats": stats, "curve": mtm, "buy_hold": bh,
            "months": [{"month": k, "ret_pct": (v[1] / v[0] - 1) * 100, "trades": v[2]} for k, v in sorted(months.items())],
            "years": [{"year": k, "ret_pct": (v[1] / v[0] - 1) * 100, "trades": v[2]} for k, v in sorted(years.items())],
            "trades": rows, "params": P,
            "data": {"from": iso(b["t"][0])[:10], "to": iso(b["t"][-1])[:10], "bars": b["n"]}}
