#!/usr/bin/env python3
"""Download CME futures 1-minute candles (NQ, MNQ, ES, MES, GC, MGC, CL ...) from Databento for the backtester.
Standard library only (Python 3.9+). Databento is paid per download, but new accounts get free credit, and 1-minute
candles of one market cost very little. The script always shows the price first and asks before it downloads.

1. Make a free account at databento.com and copy your API key (Portal -> API keys).
2. Put the key in tools/databento_key.txt (one line; that file is in .gitignore, never commit or share it),
   or set the environment variable DATABENTO_API_KEY.
3. From the open-backtester folder (use "py" instead of "python3" on Windows):
       python3 tools/fetch_databento.py                         NQ, 5 years (shows the cost, asks before buying)
       python3 tools/fetch_databento.py --symbols NQ,MNQ --years 3
       python3 tools/fetch_databento.py --cost-only             only show what it would cost
       python3 tools/fetch_databento.py --stocks --symbols TQQQ,QQQ   US stocks / ETFs (consolidated, from 2023-03-28)

Saved as data/NQ_1m.csv.gz (MNQ_1m ...): continuous front-month contract (rolled by volume), one price per candle.
The backtester charges costs from data/markets.json instead of a spread: by default 0.0003% fee + 0.001%
slippage per side (about $2 per side per NQ contract and a quarter-point tick at NQ ~26,000; edit it for your broker).
Note: continuous contracts are not back-adjusted, so prices jump a little on quarterly roll days.
"""
import argparse
import base64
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
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.environ.get("OB_DATA") or os.path.join(os.path.dirname(HERE), "data")
KEY_FILE = os.path.join(HERE, "databento_key.txt")
API = "https://hist.databento.com/v0/"
DATASET = "GLBX.MDP3"                      # CME Globex
COSTS = {"fee_pct": 0.0003, "slippage_pct": 0.001}
STOCK_DATASET = "EQUS.MINI"                 # US stocks, all exchanges combined; history starts 2023-03-28
STOCK_START = dt.date(2023, 3, 28)
STOCK_COSTS = {"fee_pct": 0.0, "slippage_pct": 0.01}     # no commission; ~1 cent spread/slippage on a $50-100 ETF


def ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def api_key():
    k = os.environ.get("DATABENTO_API_KEY", "").strip()
    if not k and os.path.exists(KEY_FILE):
        with open(KEY_FILE, encoding="utf-8") as f:
            k = f.read().strip()
        try:
            os.chmod(KEY_FILE, 0o600)
        except OSError:
            pass
    if not k:
        sys.exit(f"No API key. Put your Databento key in {KEY_FILE} (one line) - see the top of this file.")
    return k


def call(endpoint, params, key, timeout=300, post=False):
    """GET with query parameters (metadata), or POST with form data (timeseries.get_range), as in Databento's docs."""
    auth = base64.b64encode((key + ":").encode()).decode()
    headers = {"Authorization": "Basic " + auth, "Accept-Encoding": "identity"}
    if post:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(API + endpoint, data=urllib.parse.urlencode(params).encode(), headers=headers, method="POST")
    else:
        req = urllib.request.Request(API + endpoint + "?" + urllib.parse.urlencode(params), headers=headers)
    for k in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx()) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:400]
            if e.code in (401, 403):
                sys.exit(f"Databento refused the key ({e.code}). Check tools/databento_key.txt. {body}")
            if e.code in (400, 404, 422):
                raise RuntimeError(f"Databento: {e.code} {body}") from None
            time.sleep(3 * (k + 1))
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(3 * (k + 1))
    raise RuntimeError("could not reach Databento")


def parse_iso(ts):
    """'2024-01-02T14:30:00.000000000Z' -> UTC ms (nanosecond digits cut to microseconds)."""
    ts = ts.strip().replace("Z", "")
    if "." in ts:
        head, frac = ts.split(".", 1)
        ts = head + "." + frac[:6]
    d = dt.datetime.fromisoformat(ts)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp() * 1000)


def params_for(sym, start, end, stock=False):
    if stock:
        return {"dataset": STOCK_DATASET, "symbols": sym, "stype_in": "raw_symbol", "schema": "ohlcv-1m",
                "start": start.isoformat(), "end": end.isoformat()}
    return {"dataset": DATASET, "symbols": f"{sym}.v.0", "stype_in": "continuous", "schema": "ohlcv-1m",
            "start": start.isoformat(), "end": end.isoformat()}


def available_end(dataset, key):
    """Last day Databento has data for (its 'end' is exclusive), so requests never ask past it."""
    import re
    try:
        r = json.loads(call("metadata.get_dataset_range", {"dataset": dataset}, key, 60) or b"{}")
        end = str(r.get("end") or r.get("end_date") or "")
        if end:
            return dt.date.fromisoformat(end[:10])          # whole days only: never past what is there
    except (RuntimeError, ValueError, TypeError) as e:
        m = re.search(r"available up to '(\d{4}-\d{2}-\d{2})", str(e))
        if m:
            return dt.date.fromisoformat(m.group(1))
    return None


def months(start, end):
    a = dt.date(start.year, start.month, 1)
    while a < end:
        b = (a.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield max(a, start), min(b, end)
        a = b


def main():
    ap = argparse.ArgumentParser(description="CME futures 1-minute candles from Databento")
    ap.add_argument("--symbols", default="NQ")
    ap.add_argument("--years", type=float, default=5)
    ap.add_argument("--cost-only", action="store_true")
    ap.add_argument("--yes", action="store_true", help="don't ask before downloading")
    ap.add_argument("--stocks", action="store_true", help="US stocks / ETFs (e.g. TQQQ, QQQ, SPY) instead of CME futures")
    args = ap.parse_args()
    key = api_key()
    end = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=int(args.years * 365.25))
    if args.stocks and start < STOCK_START:
        start = STOCK_START
    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    last = available_end(STOCK_DATASET if args.stocks else DATASET, key)
    if last and end > last:
        end = last                                    # Databento publishes with a delay of a day or two
    total = 0.0
    for sym in syms:
        c = float(call("metadata.get_cost", params_for(sym, start, end, args.stocks), key, 60) or 0)
        total += c
        print(f"{sym}: 1-minute candles {start} -> {end}: about ${c:.2f}")
    if args.cost_only:
        return
    if not args.yes and input(f"Download for about ${total:.2f} of your Databento credit? [y/N] ").strip().lower() != "y":
        print("Nothing downloaded.")
        return
    os.makedirs(HIST, exist_ok=True)
    info_path = os.path.join(HIST, "markets.json")
    for sym in syms:
        rows, t0 = {}, time.time()
        for a, b in months(start, end):
            p = dict(params_for(sym, a, b, args.stocks), encoding="csv", pretty_px="true", pretty_ts="false", map_symbols="true",
                     compression="none")
            raw = call("timeseries.get_range", p, key, post=True).decode()
            for r in csv.DictReader(io.StringIO(raw)):
                try:
                    ts = r["ts_event"]
                    if ts.isdigit():
                        t = int(ts) // 1_000_000                            # ns -> ms
                    else:                                                   # ISO text, if Databento sends that
                        t = parse_iso(ts)
                    o, h, l, c = (float(r[x]) for x in ("open", "high", "low", "close"))
                    rows[t] = (o, h, l, c, float(r.get("volume") or 0))
                except (KeyError, ValueError):
                    continue
            print(f"\r  {sym}: {a:%Y-%m} · {len(rows):,} candles", end="", flush=True)
        print()
        if not rows:
            print(f"  {sym}: nothing returned - check the symbol (e.g. NQ, MNQ, ES, GC).")
            continue
        path = os.path.join(HIST, f"{sym}_1m.csv.gz")
        with gzip.open(path + ".tmp", "wt", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time_utc_ms", "bid_o", "bid_h", "bid_l", "bid_c", "ask_o", "ask_h", "ask_l", "ask_c", "volume"])
            for t in sorted(rows):
                o, h, l, c, v = rows[t]
                w.writerow([t, o, h, l, c, o, h, l, c, v])
        os.replace(path + ".tmp", path)
        info = {}
        if os.path.exists(info_path):
            try:
                with open(info_path, encoding="utf-8") as f:
                    info = json.load(f)
            except ValueError:
                info = {}
        old = info.get(sym, {})
        cost = STOCK_COSTS if args.stocks else COSTS
        info[sym] = {"exchange": "US stock / ETF (Databento EQUS.MINI)" if args.stocks else "CME futures (Databento, continuous front month)",
                     "symbol": sym, "fee_pct": old.get("fee_pct", cost["fee_pct"]), "slippage_pct": old.get("slippage_pct", cost["slippage_pct"])}
        with open(info_path, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2)
        first = dt.datetime.fromtimestamp(min(rows) / 1000, dt.timezone.utc).date()
        print(f"  saved {os.path.basename(path)}: {len(rows):,} candles from {first} ({time.time() - t0:.0f}s)")
    print(f"\nRestart the backtester (open_backtester.command): {', '.join(syms)} appear in the market lists.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
