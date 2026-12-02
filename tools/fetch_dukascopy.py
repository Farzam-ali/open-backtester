#!/usr/bin/env python3
"""Download years of free 1-minute BID + ASK candles from Dukascopy (a Swiss bank's public price archive) for the
backtester: forex, gold, silver and stock indices. No account, no API key. Standard library only (Python 3.9+).

Run from the open-backtester folder (on Windows type "py" instead of "python3"):
    python3 tools/fetch_dukascopy.py                          gold, 5 years
    python3 tools/fetch_dukascopy.py --symbols GOLD,US100,EURUSD --years 5
    python3 tools/fetch_dukascopy.py --list                   the markets it knows

Saved as data/DK_<MARKET>_1m.csv.gz (DK_GOLD, DK_US100 ...) with bid and ask prices, so the backtester pays the real
spread. It can be stopped (Ctrl+C) and run again: finished months are cached in data/_dukascopy_cache/.
Note: Dukascopy's spreads are a bank's (ECN) spreads, usually tighter than a retail broker's, so costs look a bit lower.
Check Dukascopy's terms of use before you use or share the data.
"""
import argparse
import csv
import random
import datetime as dt
import gzip
import json
import lzma
import os
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.environ.get("OB_DATA") or os.path.join(ROOT, "data")
CACHE = os.path.join(HIST, "_dukascopy_cache")
URL = "https://datafeed.dukascopy.com/datafeed/{inst}/{y}/{m:02d}/{d:02d}/{side}_candles_min_1.bi5"
# our name -> (Dukascopy instrument, price divisor). The divisor is checked against a daily file of the same market when
# there is one, and corrected automatically if it is off by a power of 10.
MARKETS = {
    "GOLD": ("XAUUSD", 1000), "SILVER": ("XAGUSD", 1000),
    "US100": ("USATECHIDXUSD", 1000), "US500": ("USA500IDXUSD", 1000), "US30": ("USA30IDXUSD", 1000),
    "DE40": ("DEUIDXEUR", 1000), "UK100": ("GBRIDXGBP", 1000), "J225": ("JPNIDXJPY", 1000),
    "EURUSD": ("EURUSD", 100000), "GBPUSD": ("GBPUSD", 100000), "AUDUSD": ("AUDUSD", 100000),
    "USDCAD": ("USDCAD", 100000), "USDCHF": ("USDCHF", 100000), "NZDUSD": ("NZDUSD", 100000),
    "USDJPY": ("USDJPY", 1000), "EURJPY": ("EURJPY", 1000), "GBPJPY": ("GBPJPY", 1000),
    "BTCUSD": ("BTCUSD", 10), "ETHUSD": ("ETHUSD", 10), "OIL_CRUDE": ("LIGHTCMDUSD", 1000),
}
REC = struct.Struct(">IIIIIf")        # seconds from 00:00 UTC, open, close, low, high, volume


def ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


CTX = ctx()


THREADS = 4                           # Dukascopy throttles busy downloaders, so keep this small (--threads)


class Failed(Exception):
    pass


def get(url):
    """Bytes ('' for a day with no data). Retries with growing pauses (about 4 minutes in all) when Dukascopy
    throttles or the connection drops; raises Failed if the day still can't be downloaded."""
    last = ""
    for k in range(8):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (backtester)"})
            with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return b""
            last = f"HTTP {e.code}"
        except ssl.SSLCertVerificationError:
            sys.exit("\nSSL certificate problem. On a Mac run once:  open '/Applications/Python 3*/Install Certificates.command'\n"
                     "or:  pip3 install certifi   then try again.")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        time.sleep(min(60, 2 ** (k + 1)) + random.random() * 2)
    raise Failed(f"{url.split('/datafeed/')[-1]} ({last})")


def day_candles(inst, day, side, div):
    """{utc_ms: (o, h, l, c, v)} for one UTC day and one side (BID / ASK); None if it could not be downloaded."""
    try:
        raw = get(URL.format(inst=inst, y=day.year, m=day.month - 1, d=day.day, side=side))   # month is 0-based in the URL
    except Failed as e:
        print(f"\n  could not download {e} - skipped, run again later to fill it in", flush=True)
        return None
    if not raw:
        return {}
    try:
        data = lzma.decompress(raw)
    except lzma.LZMAError:
        return {}
    base = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    out = {}
    for i in range(0, len(data) - REC.size + 1, REC.size):
        s, o, f2, f3, f4, v = REC.unpack_from(data, i)
        if o == 0:
            continue
        c, lo, hi = f2, f3, f4                              # Dukascopy order: open, close, low, high
        if not (lo <= min(o, c) and hi >= max(o, c)):       # safety net, in case the order is open, high, low, close
            hi, lo, c = f2, f3, f4
        out[base + s * 1000] = (o / div, hi / div, lo / div, c / div, v)
    return out


def month_rows(inst, y, m, div):
    days = []
    d = dt.date(y, m, 1)
    while d.month == m:
        if d.weekday() != 5 or inst in ("BTCUSD", "ETHUSD"):         # Saturdays are empty for everything but crypto
            days.append(d)
        d += dt.timedelta(days=1)
    rows = []
    with ThreadPoolExecutor(THREADS) as ex:
        bids = list(ex.map(lambda x: day_candles(inst, x, "BID", div), days))
        asks = list(ex.map(lambda x: day_candles(inst, x, "ASK", div), days))
    complete = all(x is not None for x in bids + asks)
    for b, a in zip(bids, asks):
        if b is None or a is None:
            continue
        for t in sorted(b):
            if t in a:
                bo, bh, bl, bc, v = b[t]
                ao, ah, al, ac, _ = a[t]
                rows.append([t, bo, bh, bl, bc, ao, ah, al, ac, round(v, 4)])
    return rows, complete


def check_scale(name, rows):
    """Compare with data/<MARKET>_1d.csv.gz (if any) and fix a price scale that is off by a power of 10."""
    path = os.path.join(HIST, f"{name}_1d.csv.gz")
    if not rows or not os.path.exists(path):
        return 1.0
    ref = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r)
        for x in r:
            try:
                ref[int(x[0]) // 86_400_000] = (float(x[4]) + float(x[8])) / 2
            except (ValueError, IndexError):
                continue
    ratios = []
    for row in rows[:: max(1, len(rows) // 200)]:
        dkey = row[0] // 86_400_000
        if dkey in ref and ref[dkey] > 0:
            ratios.append(ref[dkey] / ((row[4] + row[8]) / 2))
    if not ratios:
        return 1.0
    r = sorted(ratios)[len(ratios) // 2]
    import math
    f = 10.0 ** round(math.log10(r))
    return f if f != 1.0 else 1.0


def main():
    ap = argparse.ArgumentParser(description="Free 1-minute bid/ask history from Dukascopy")
    ap.add_argument("--symbols", default="GOLD")
    ap.add_argument("--years", type=float, default=5)
    ap.add_argument("--threads", type=int, default=THREADS, help="parallel downloads (lower it if you see throttling)")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    globals()["THREADS"] = max(1, min(16, args.threads))
    if args.list:
        print("Markets:", ", ".join(MARKETS))
        return
    os.makedirs(CACHE, exist_ok=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    start = today - dt.timedelta(days=int(args.years * 365.25))
    for name in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        if name not in MARKETS:
            print(f"{name}: unknown. Use one of: {', '.join(MARKETS)}")
            continue
        inst, div = MARKETS[name]
        t0, rows, gaps = time.time(), [], []
        y, m = start.year, start.month
        while (y, m) <= (today.year, today.month):
            cpath = os.path.join(CACHE, f"{name}_{y}-{m:02d}.json.gz")
            finished = (y, m) < (today.year, today.month)
            if finished and os.path.exists(cpath):
                with gzip.open(cpath, "rt", encoding="utf-8") as f:
                    got = json.load(f)
            else:
                got, complete = month_rows(inst, y, m, div)
                if not complete:
                    gaps.append(f"{y}-{m:02d}")
                if finished and got and complete:          # months with skipped days are downloaded again next run
                    with gzip.open(cpath, "wt", encoding="utf-8") as f:
                        json.dump(got, f)
            rows.extend(r for r in got if r[0] // 86_400_000 >= (start - dt.date(1970, 1, 1)).days)
            print(f"\r  {name}: {y}-{m:02d} · {len(rows):,} one-minute candles", end="", flush=True)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        print()
        if gaps:
            print(f"  {name}: some days could not be downloaded in {', '.join(gaps)} - run the same command again "
                  f"to fill them in (finished months are not downloaded twice).")
        if not rows:
            print(f"  {name}: nothing downloaded (is datafeed.dukascopy.com reachable?)")
            continue
        f = check_scale(name, rows)
        if f != 1.0:
            print(f"  {name}: price scale corrected x{f:g} to match the daily file")
            rows = [[r[0]] + [x * f for x in r[1:9]] + [r[9]] for r in rows]
        path = os.path.join(HIST, f"DK_{name}_1m.csv.gz")
        with gzip.open(path + ".tmp", "wt", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["time_utc_ms", "bid_o", "bid_h", "bid_l", "bid_c", "ask_o", "ask_h", "ask_l", "ask_c", "volume"])
            for r in rows:
                w.writerow([r[0]] + [round(x, 6) for x in r[1:9]] + [r[9]])
        os.replace(path + ".tmp", path)
        first = dt.datetime.fromtimestamp(rows[0][0] / 1000, dt.timezone.utc).date()
        last = dt.datetime.fromtimestamp(rows[-1][0] / 1000, dt.timezone.utc).date()
        mid = (rows[-1][4] + rows[-1][8]) / 2
        print(f"  saved {os.path.basename(path)}: {first} -> {last}, last price {mid:,.5g} ({time.time() - t0:.0f}s)")
    print("\nRestart the backtester (open_backtester.command) to see the DK_ markets.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue (finished months are cached).")
