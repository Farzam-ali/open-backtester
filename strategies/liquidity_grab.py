"""Liquidity grab -> retest - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Liquidity grab -> retest", "res": "1m",
    "about": "A candle wicks beyond a liquidity level (previous day high/low, Asian range or 20-candle swing) and closes back inside, "
             "in the session. Enter on the retest within N candles (limit at the level, or a confirming candle). Stop beyond the grab "
             "extreme + 0.1 ATR, target in R, flat at 20:00 UTC. One trade a day.",
    "params": [
        p("tf", "Candle minutes", 5, "select", options=[5, 15], group="Signal"),
        p("level", "Liquidity level", "previous day high/low", "select",
          options=["previous day high/low", "Asian range (00-07 UTC)", "20-candle swing"], group="Signal"),
        p("entry", "Entry", "limit at the level", "select", options=["limit at the level", "confirming candle"], group="Signal"),
        p("window", "Retest within N candles", 6, min=1, max=50, group="Signal"),
        p("bias", "Only with the 1-hour trend (close vs EMA50)", False, "bool", group="Signal"),
        p("from_hour", "Session from (UTC hour)", 7, min=0, max=23, group="Times"),
        p("to_hour", "Session to (UTC hour)", 16, min=1, max=24, group="Times"),
        p("flat_hour", "Close everything at (UTC hour)", 20, min=1, max=24, group="Times"),
        p("stop_buffer", "Stop beyond the grab (x ATR)", 0.1, min=0, max=3, step=0.05, group="Exits"),
        p("target_r", "Target (R)", 2.0, min=0.3, max=10, step=0.1, group="Exits"),
        p("risk", "Risk per trade %", 1.0, min=0.1, max=5, step=0.1, group="Size"),
    ] + SIDES,
}


def atr_ewm(cs, n=14):
    """ATR: Wilder smoothing (ewm alpha 1/n) seeded with the first true range."""
    out, a, pc = [], None, None
    for c in cs:
        tr = c["h"] - c["l"] if pc is None else max(c["h"] - c["l"], abs(c["h"] - pc), abs(c["l"] - pc))
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
        pc = c["c"]
    return out


def exit_lgr(b, i, d, entry, stop, target, E):
    """Exits: minutes i..E-1; stop wins ties (exactly at the stop in the fill minute); the target is not
    counted in the fill minute; otherwise out at the close of minute E-1."""
    if d > 0:
        op, adv, fav, cl = b["bo"], b["bl"], b["bh"], b["bc"]
    else:
        op, adv, fav, cl = b["ao"], b["ah"], b["al"], b["ac"]
    for k in range(i, E):
        if (d > 0 and adv[k] <= stop) or (d < 0 and adv[k] >= stop):
            px = stop if k == i else (min(op[k], stop) if d > 0 else max(op[k], stop))
            return k, with_fee(b, px, d), "stop"
        if k > i and target is not None and ((d > 0 and fav[k] >= target) or (d < 0 and fav[k] <= target)):
            return k, with_fee(b, target, d), "target"
    k = max(i, E - 1)
    return k, with_fee(b, cl[k], d), "time"


def lgr_fill(b, cs, k, d, H, L, day, close_t, W, E, entry):
    lv = H[k] if d < 0 else L[k]
    ext = cs[k]["h"] if d < 0 else cs[k]["l"]
    last = min(k + W, len(cs) - 1)
    if entry == "limit at the level":
        j_end = last
        for j in range(k + 1, last + 1):
            if day[j] != day[k]:
                j_end = j - 1
                break
            if (d < 0 and cs[j]["c"] > ext) or (d > 0 and cs[j]["c"] < ext):
                j_end = j
                break
        if j_end <= k:
            return None
        a, z = first_index_at(b, close_t[k]), min(first_index_at(b, close_t[j_end]), E)
        for i in range(a, z):
            if d < 0 and b["bh"][i] >= lv:
                return i, max(lv, b["bo"][i]), ext
            if d > 0 and b["al"][i] <= lv:
                return i, min(lv, b["ao"][i]), ext
        return None
    for j in range(k + 1, last + 1):
        c = cs[j]
        if day[j] != day[k] or (d < 0 and c["c"] > ext) or (d > 0 and c["c"] < ext):
            return None
        if (d < 0 and c["h"] >= lv and c["c"] < lv) or (d > 0 and c["l"] <= lv and c["c"] > lv):
            i = first_index_at(b, close_t[j])
            if i >= E:
                return None
            return i, (b["bo"][i] if d < 0 else b["ao"][i]), (max(ext, c["h"]) if d < 0 else min(ext, c["l"]))
    return None


def run(P, b):
    tf = int(P["tf"])
    cs = candles(b, tf)
    t = b["t"]
    n = len(cs)
    atr = atr_ewm(cs)
    step = tf * MIN
    hour = [(c["t"] % DAY) // HOUR for c in cs]
    day = [c["t"] // DAY for c in cs]
    wd = [(x + 3) % 7 < 5 for x in day]
    close_t = [c["t"] + step for c in cs]
    # liquidity levels
    lvl = P["level"]
    H, L = [None] * n, [None] * n
    if lvl == "previous day high/low":
        dh, dl = {}, {}
        for i in range(b["n"]):
            k = t[i] // DAY
            if (k + 3) % 7 < 5:
                dh[k] = max(dh.get(k, b["mh"][i]), b["mh"][i])
                dl[k] = min(dl.get(k, b["ml"][i]), b["ml"][i])
        ks = sorted(dh)
        prev = {ks[j]: (dh[ks[j - 1]], dl[ks[j - 1]]) for j in range(1, len(ks))}
        for j in range(n):
            if day[j] in prev:
                H[j], L[j] = prev[day[j]]
    elif lvl == "Asian range (00-07 UTC)":
        ah, al = {}, {}
        for j in range(n):
            if hour[j] < 7:
                ah[day[j]] = max(ah.get(day[j], cs[j]["h"]), cs[j]["h"])
                al[day[j]] = min(al.get(day[j], cs[j]["l"]), cs[j]["l"])
        for j in range(n):
            if hour[j] >= 7 and day[j] in ah:
                H[j], L[j] = ah[day[j]], al[day[j]]
    else:                                                    # 20-candle swing high / low (previous 20 candles)
        for j in range(20, n):
            H[j] = max(c["h"] for c in cs[j - 20:j])
            L[j] = min(c["l"] for c in cs[j - 20:j])
    # 1-hour bias: last completed hour's close vs its EMA50
    bias = [0] * n
    if P["bias"]:
        hb = candles(b, 60)
        e50 = ema_first([x["c"] for x in hb], 50)
        ends = [x["t"] + HOUR for x in hb]
        sg = [1 if x["c"] > e else -1 if x["c"] < e else 0 for x, e in zip(hb, e50)]
        q = 0
        for j in range(n):
            while q + 1 < len(ends) and ends[q + 1] <= close_t[j]:
                q += 1
            bias[j] = sg[q] if ends[q] <= close_t[j] else 0
    s0, s1 = int(P["from_hour"]), int(P["to_hour"])
    W, buf, tgt = int(P["window"]), P["stop_buffer"], P["target_r"]
    by_day = {}
    for k in range(n):
        if H[k] is None or not (s0 <= hour[k] < s1) or not wd[k]:
            continue
        sh = cs[k]["h"] > H[k] and cs[k]["c"] < H[k] and P["shorts"] and (not P["bias"] or bias[k] < 0)
        lo = cs[k]["l"] < L[k] and cs[k]["c"] > L[k] and P["longs"] and (not P["bias"] or bias[k] > 0)
        if sh or lo:
            by_day.setdefault(day[k], []).append((k, sh, lo))
    trades = []
    for dk, ev in sorted(by_day.items()):
        E = first_index_at(b, dk * DAY + int(P["flat_hour"]) * HOUR)
        cands = []
        for k, sh, lo in ev:
            if not atr[k] > 0:
                continue
            for d in ((-1,) if sh else ()) + ((1,) if lo else ()):
                f = lgr_fill(b, cs, k, d, H, L, day, close_t, W, E, P["entry"])
                if f:
                    cands.append((f[0], k, d, f))
        for i, k, d, (_, px, ext) in sorted(cands, key=lambda x: (x[0], x[1])):
            stop = ext + buf * atr[k] if d < 0 else ext - buf * atr[k]
            risk = (px - stop) * d
            if risk < 0.3 * atr[k] or i >= E or P.get("_blocked", NO_NEWS)(t[i]):
                continue
            e_ = px * (1 + d * b.get("fee", 0.0))
            k2, x_, why = exit_lgr(b, i, d, e_, stop, e_ + d * tgt * risk, E)
            R = (x_ - e_) * d / risk
            trades.append(mk_trade(t[i], t[k2], d, e_, x_, why, (x_ / e_ - 1) * d, R, P["risk"] / 100 * R))
            break
    return {"trades": trades}
