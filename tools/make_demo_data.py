#!/usr/bin/env python3
"""Make data/DEMO_1m.csv.gz: 3 months of SYNTHETIC 1-minute bid/ask candles (a random walk, not a real market), so the
app works right after you download it. Random data has no edge, so results on it are luck plus the spread - a big,
consistent profit on it usually means a bug (often: peeking into the future). That makes it a handy test too.

    python3 tools/make_demo_data.py            (on Windows: py tools/make_demo_data.py)
"""
import gzip
import json
import math
import os
import random
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("OB_DATA") or os.path.join(ROOT, "data")


def main(days=91, seed=42):
    rnd = random.Random(seed)
    t0 = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    price, vol_year, spread = 100.0, 0.20, 0.02
    per_min = vol_year / math.sqrt(252 * 1440)
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, "DEMO_1m.csv.gz")
    n = 0
    with gzip.GzipFile(path + ".tmp", "wb", mtime=0) as raw:
        raw.write(b"time_utc_ms,bid_o,bid_h,bid_l,bid_c,ask_o,ask_h,ask_l,ask_c,volume\n")
        for m in range(days * 1440):
            t = t0 + m * 60_000
            wd = datetime.fromtimestamp(t / 1000, timezone.utc).weekday()
            if wd >= 5:                                          # closed at the weekend, like forex / gold / indices
                continue
            hour = (t // 3_600_000) % 24
            busy = 1.8 if 13 <= hour < 20 else 1.2 if 7 <= hour < 13 else 0.7      # more movement in the US / EU hours
            o = price
            path_ = [o]
            for _ in range(4):
                path_.append(path_[-1] * math.exp(rnd.gauss(0, per_min * busy / 2)))
            c = path_[-1]
            h, l = max(path_), min(path_)
            price = c
            v = int(rnd.expovariate(1 / (200 * busy)))
            row = [o, h, l, c]
            bid = [x - spread / 2 for x in row]
            ask = [x + spread / 2 for x in row]
            raw.write((f"{t}," + ",".join(f"{x:.4f}" for x in bid + ask) + f",{v}\n").encode())
            n += 1
    os.replace(path + ".tmp", path)
    info_path = os.path.join(DATA, "markets.json")
    try:
        with open(info_path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {}
    info.setdefault("DEMO", {"description": "Synthetic random walk - for trying the app, not a real market"})
    with open(info_path, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    print(f"wrote {n} candles to {path}")


if __name__ == "__main__":
    main()
