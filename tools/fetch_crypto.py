#!/usr/bin/env python3
"""Download crypto candles from Binance (or Bybit) for Open Backtester. Free, no account, no API key.
Standard library only. Run from the open-backtester folder (on Windows type "py" instead of "python3"):

    python3 tools/fetch_crypto.py                           Binance USDT-M futures BTCUSDT: 24 months of
                                                            1-minute candles + full daily history + funding
    python3 tools/fetch_crypto.py --months 36               more 1-minute history (Binance futures: since 2019-09)
    python3 tools/fetch_crypto.py --symbols BTCUSDT,ETHUSDT,SOLUSDT
    python3 tools/fetch_crypto.py --market spot             Binance spot instead of futures (no funding)
    python3 tools/fetch_crypto.py --exchange bybit          Bybit USDT perpetual (if Binance is blocked for you)

Saved in data/ (the backtester reads them directly):
    BINANCE_BTCUSDT_1m.csv.gz, BINANCE_BTCUSDT_1d.csv.gz, BINANCE_BTCUSDT_funding.csv
    (BINANCESPOT_... for spot, BYBIT_... for Bybit)
Exchange candles have one price (no bid/ask), so the backtester charges costs instead of a spread: the trading fee
and slippage per side in data/markets.json (taker fee: Binance futures 0.05%, spot 0.10%, Bybit 0.055%;
slippage 0.01%). Edit that file to match your fee tier. Futures positions also pay / receive the real funding rates.
It can be stopped (Ctrl+C) and run again; months already downloaded are kept in data/_exchange_cache/.
"""
import argparse
import csv
import datetime as dt
import gzip
import io
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.environ.get("OB_DATA") or os.path.join(ROOT, "data")
CACHE = os.path.join(HIST, "_exchange_cache")
INFO = os.path.join(HIST, "markets.json")
UA = {"User-Agent": "open-backtester"}

EXCHANGES = {
    ("binance", "futures"): {"prefix": "BINANCE", "name": "Binance USDT-M futures", "fee": 0.05,
                             "archive": "https://data.binance.vision/data/futures/um", "api": "https://fapi.binance.com/fapi/v1"},
    ("binance", "spot"): {"prefix": "BINANCESPOT", "name": "Binance spot", "fee": 0.10,
                          "archive": "https://data.binance.vision/data/spot", "api": "https://api.binance.com/api/v3"},
    ("bybit", "futures"): {"prefix": "BYBIT", "name": "Bybit USDT perpetual", "fee": 0.055, "api": "https://api.bybit.com/v5"},
    ("bybit", "spot"): {"prefix": "BYBITSPOT", "name": "Bybit spot", "fee": 0.10, "api": "https://api.bybit.com/v5"},
}


def ssl_ctx():
    try:
        import certifi                      # python.org installs on macOS may lack system certificates
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


CTX = ssl_ctx()


def get(url, tries=5):
    """Bytes, or None for 404. Retries network errors."""
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90, context=CTX) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 400):
                return None
            if e.code in (403, 451):
                sys.exit(f"\nThe exchange refused the download ({e.code}) - it may be blocked in your country. "
                         f"Try --exchange bybit (or the other one).")
            time.sleep(2 * (k + 1))
        except ssl.SSLCertVerificationError:
            sys.exit("\nSSL certificate problem. On a Mac run once:  open '/Applications/Python 3*/Install Certificates.command'\n"
                     "or:  pip3 install certifi   then try again.")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(2 * (k + 1))
    raise RuntimeError("could not download " + url)


def to_ms(x):
    t = int(float(x))
    if t > 10 ** 14:          # Binance spot files switched to microseconds in 2025
        t //= 1000
    return t


def kline_rows(text):
    """Binance kline CSV (with or without header) -> [(t_ms, o, h, l, c, v)]."""
    out = []
    for r in csv.reader(io.StringIO(text)):
        if not r or not r[0][:1].isdigit():
            continue
        try:
            out.append((to_ms(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
        except (ValueError, IndexError):
            continue
    return out


def unzip(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return z.read(z.namelist()[0]).decode()


def months(start, end):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def cached(name, fetcher):
    """Keep finished (past) months on disk so a re-run only downloads what is missing."""
    path = os.path.join(CACHE, name)
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    rows = fetcher()
    if rows is not None:
        os.makedirs(CACHE, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(rows, f)
    return rows


# ─── Binance: monthly zip files from data.binance.vision, plus the REST API for the current month
def binance_klines(ex, sym, interval, start, end, today):
    rows = []
    for y, m in months(start, end):
        tag = f"{y}-{m:02d}"
        url = f"{ex['archive']}/monthly/klines/{sym}/{interval}/{sym}-{interval}-{tag}.zip"
        if (y, m) < (today.year, today.month):
            got = cached(f"{ex['prefix']}_{sym}_{interval}_{tag}.json.gz", lambda: (lambda b: kline_rows(unzip(b)) if b else None)(get(url)))
            if got:
                rows.extend(got)
                print(f"\r  {sym} {interval} {tag}: {len(rows):,} candles      ", end="", flush=True)
                continue
        # current month (or a month not archived yet): REST API, 1000 candles per call
        rows.extend(binance_api(ex, sym, interval, int(dt.datetime(y, m, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)))
        print(f"\r  {sym} {interval} {tag}: {len(rows):,} candles (API)  ", end="", flush=True)
    return rows


def binance_api(ex, sym, interval, t0):
    rows, step = [], {"1m": 60_000, "1d": 86_400_000}[interval]
    end_ms = int(time.time() * 1000)
    month_end = (dt.datetime.fromtimestamp(t0 / 1000, dt.timezone.utc).replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    stop = min(end_ms, int(month_end.timestamp() * 1000))
    t = t0
    while t < stop:
        b = get(f"{ex['api']}/klines?symbol={sym}&interval={interval}&startTime={t}&limit=1000")
        data = json.loads(b) if b else []
        if not data:
            break
        for k in data:
            if k[0] < stop and k[6] < end_ms:          # closed candles only
                rows.append((to_ms(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])))
        t = data[-1][0] + step
        time.sleep(0.15)
    return rows


def binance_funding(ex, sym, start, today):
    rows = []
    for y, m in months(start, today):
        tag = f"{y}-{m:02d}"
        if (y, m) < (today.year, today.month):
            url = f"{ex['archive']}/monthly/fundingRate/{sym}/{sym}-fundingRate-{tag}.zip"

            def fetch():
                b = get(url)
                if not b:
                    return None
                out = []
                for r in csv.reader(io.StringIO(unzip(b))):
                    if r and r[0][:1].isdigit():
                        out.append((to_ms(r[0]), float(r[-1])))
                return out
            got = cached(f"{ex['prefix']}_{sym}_funding_{tag}.json.gz", fetch)
            if got:
                rows.extend(got)
                continue
        t = int(dt.datetime(y, m, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
        b = get(f"{ex['api']}/fundingRate?symbol={sym}&startTime={t}&limit=1000")
        for x in (json.loads(b) if b else []):
            rows.append((int(x["fundingTime"]), float(x["fundingRate"])))
    return rows


# ─── Bybit: REST API only (1000 candles per call, newest first)
def bybit_klines(ex, sym, interval, start, end_ms, category):
    rows, iv, step = [], {"1m": "1", "1d": "D"}[interval], {"1m": 60_000, "1d": 86_400_000}[interval]
    t = int(dt.datetime(start.year, start.month, start.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    while t < end_ms:
        b = get(f"{ex['api']}/market/kline?category={category}&symbol={sym}&interval={iv}&start={t}&end={min(end_ms, t + 999 * step)}&limit=1000")
        lst = (json.loads(b).get("result") or {}).get("list") or [] if b else []
        for k in lst:
            ts = int(k[0])
            if ts + step <= end_ms:
                rows.append((ts, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])))
        t += 1000 * step
        if len(rows) % 20000 < 1000:
            print(f"\r  {sym} {interval}: {len(rows):,} candles   ", end="", flush=True)
        time.sleep(0.06)
    return rows


def bybit_funding(ex, sym, start_ms):
    rows, end = [], int(time.time() * 1000)
    while end > start_ms:
        b = get(f"{ex['api']}/market/funding/history?category=linear&symbol={sym}&endTime={end}&limit=200")
        lst = (json.loads(b).get("result") or {}).get("list") or [] if b else []
        if not lst:
            break
        for x in lst:
            rows.append((int(x["fundingRateTimestamp"]), float(x["fundingRate"])))
        end = int(lst[-1]["fundingRateTimestamp"]) - 1
        time.sleep(0.06)
    return rows


# ─── Save
def save(path, rows):
    seen, n = set(), 0
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time_utc_ms", "bid_o", "bid_h", "bid_l", "bid_c", "ask_o", "ask_h", "ask_l", "ask_c", "volume"])
        for t, o, h, l, c, v in sorted(rows):
            if t in seen or c <= 0:
                continue
            seen.add(t)
            w.writerow([t, o, h, l, c, o, h, l, c, round(v, 6)])     # one price: bid = ask
            n += 1
    os.replace(tmp, path)
    return n


def main():
    ap = argparse.ArgumentParser(description="Download Binance / Bybit candles for the backtester")
    ap.add_argument("--exchange", default="binance", choices=["binance", "bybit"])
    ap.add_argument("--market", default="futures", choices=["futures", "spot"])
    ap.add_argument("--symbols", default="BTCUSDT")
    ap.add_argument("--months", type=float, default=24, help="months of 1-minute candles (default 24)")
    ap.add_argument("--slippage", type=float, default=0.01, help="slippage per side in %% (default 0.01)")
    args = ap.parse_args()
    ex = EXCHANGES[(args.exchange, args.market)]
    os.makedirs(HIST, exist_ok=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    start_1m = today - dt.timedelta(days=int(args.months * 30.44))
    info = {}
    if os.path.exists(INFO):
        try:
            with open(INFO, encoding="utf-8") as f:
                info = json.load(f)
        except ValueError:
            info = {}
    print(f"{ex['name']}: {args.symbols} · 1-minute candles from {start_1m} · daily candles since listing")
    for sym in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        name = f"{ex['prefix']}_{sym}"
        t0 = time.time()
        if args.exchange == "binance":
            m1 = binance_klines(ex, sym, "1m", start_1m, today, today)
            print()
            d1 = binance_klines(ex, sym, "1d", dt.date(2017, 8, 1), today, today)
            print()
            fund = binance_funding(ex, sym, dt.date(2019, 9, 1), today) if args.market == "futures" else []
        else:
            cat = "linear" if args.market == "futures" else "spot"
            now = int(time.time() * 1000)
            m1 = bybit_klines(ex, sym, "1m", start_1m, now, cat)
            print()
            d1 = bybit_klines(ex, sym, "1d", dt.date(2018, 1, 1), now, cat)
            print()
            fund = bybit_funding(ex, sym, int(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)) if args.market == "futures" else []
        if not m1:
            print(f"  {sym}: no candles found - check the symbol (e.g. BTCUSDT).")
            continue
        n1 = save(os.path.join(HIST, f"{name}_1m.csv.gz"), m1)
        nd = save(os.path.join(HIST, f"{name}_1d.csv.gz"), d1) if d1 else 0
        entry = {"exchange": ex["name"], "symbol": sym, "fee_pct": ex["fee"], "slippage_pct": args.slippage}
        if fund:
            fpath = os.path.join(HIST, f"{name}_funding.csv")
            with open(fpath, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["time_utc_ms", "rate"])
                for t, r in sorted(set(map(tuple, fund))):
                    w.writerow([t, r])
            entry["funding_file"] = os.path.basename(fpath)
        old = info.get(name, {})
        entry["fee_pct"] = old.get("fee_pct", entry["fee_pct"])          # keep a fee you edited yourself
        info[name] = entry
        with open(INFO, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2)
        first = dt.datetime.fromtimestamp(min(r[0] for r in m1) / 1000, dt.timezone.utc).date()
        print(f"  {name}: {n1:,} one-minute candles from {first}, {nd:,} daily candles, {len(fund):,} funding rates "
              f"({time.time() - t0:.0f}s)")
    print(f"\nDone. Fees used by the backtester: {INFO}\nRestart the backtester (open_backtester.command) to see the new markets.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue (finished months are cached).")
