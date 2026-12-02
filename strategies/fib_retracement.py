"""Fibonacci retracement (38.2% default) - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Fibonacci retracement (38.2% default)", "res": "1m",
    "about": "When a swing high confirms (pivot with N candles each side), take the leg from the last swing low to it; buy the pullback "
             "to the Fib level (38.2% by default). Mirror for down-legs. Stop beyond the leg start (or the 88.6% level), target the "
             "leg end or an extension, max 2 days. Order valid 50 candles.",
    "params": [
        p("tf", "Candle minutes", 15, "select", options=[5, 15, 60], group="Signal"),
        p("pivot", "Swing = pivot with N candles each side", 5, "select", options=[3, 5, 10], group="Signal"),
        p("fib", "Fib level", 0.382, "select", options=[0.382, 0.5, 0.618, 0.705, 0.786], group="Signal"),
        p("entry", "Entry", "limit at the level", "select", options=["limit at the level", "confirming candle"], group="Signal"),
        p("min_leg_atr", "Leg at least x ATR", 2.0, min=2, max=20, step=0.5, group="Signal"),
        p("trend", "Only with the trend (EMA200)", False, "bool", group="Signal"),
        p("stop", "Stop", "beyond the leg start", "select", options=["beyond the leg start", "beyond 88.6%"], group="Exits"),
        p("target", "Target", "leg end (0%)", "select", options=["leg end (0%)", "127.2% extension", "161.8% extension"], group="Exits"),
        p("overlap", "Count overlapping setups (research mode, not an account)", False, "bool", group="Exits"),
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


def run(P, b):
    tf = int(P["tf"])
    cs = candles(b, tf)
    t = b["t"]
    n = len(cs)
    p = int(P["pivot"])
    h, l, c, o = [x["h"] for x in cs], [x["l"] for x in cs], [x["c"] for x in cs], [x["o"] for x in cs]
    atr = atr_ewm(cs)
    ema = ema_first(c, 200)
    close_t = [x["t"] + tf * MIN for x in cs]
    ph, pl = [False] * n, [False] * n
    for k in range(p, n - p):
        if h[k] > max(h[k - p:k]) and h[k] >= max(h[k + 1:k + p + 1]):
            ph[k] = True
        if l[k] < min(l[k - p:k]) and l[k] <= min(l[k + 1:k + p + 1]):
            pl[k] = True
    conf_h = [k + p for k in range(n) if ph[k]]
    conf_l = [k + p for k in range(n) if pl[k]]
    import bisect
    fib = float(P["fib"])
    tgt_f = {"leg end (0%)": 0.0, "127.2% extension": -0.272, "161.8% extension": -0.618}[P["target"]]
    setups = []
    for d, same, other in ((1, conf_h, conf_l), (-1, conf_l, conf_h)):
        if (d > 0 and not P["longs"]) or (d < 0 and not P["shorts"]):
            continue
        for q, cb in enumerate(same):
            if cb >= n - 1:
                continue
            k_end = cb - p
            j = bisect.bisect_right(other, cb)
            if j == 0:
                continue
            k_start = other[j - 1] - p
            if k_start >= k_end:
                continue
            Hx = h[k_end] if d > 0 else l[k_end]
            Ox = l[k_start] if d > 0 else h[k_start]
            rng = (Hx - Ox) * d
            a = atr[cb]
            if not a > 0 or rng < max(2.0, P["min_leg_atr"]) * a:
                continue
            if P["trend"] and (c[cb] - ema[cb]) * d <= 0:
                continue
            seg = range(k_end + 1, cb + 1)
            if (d > 0 and min(l[x] for x in seg) < Ox) or (d < 0 and max(h[x] for x in seg) > Ox):
                continue
            level = Hx - d * fib * rng
            if P["stop"] == "beyond the leg start":
                stop = Ox - d * 0.1 * a
            else:
                if fib >= 0.886:
                    continue
                stop = Hx - d * 0.886 * rng - d * 0.1 * a
            tp = Hx - d * tgt_f * rng
            nxt = same[q + 1] if q + 1 < len(same) else n - 1
            last_bar = min(cb + 50, nxt, n - 1)
            a_i, z_i = first_index_at(b, close_t[cb]), first_index_at(b, close_t[last_bar])
            if z_i <= a_i:
                continue
            fill = None
            if P["entry"] == "limit at the level":
                for i in range(a_i, z_i):
                    if d > 0 and b["al"][i] <= level:
                        fill = (i, min(level, b["ao"][i]))
                        break
                    if d < 0 and b["bh"][i] >= level:
                        fill = (i, max(level, b["bo"][i]))
                        break
            else:
                touched = False
                for jj in range(cb + 1, last_bar + 1):
                    if (d > 0 and l[jj] < Ox) or (d < 0 and h[jj] > Ox):
                        break
                    if (d > 0 and l[jj] <= level) or (d < 0 and h[jj] >= level):
                        touched = True
                    if touched and ((d > 0 and c[jj] > level and c[jj] > o[jj]) or (d < 0 and c[jj] < level and c[jj] < o[jj])):
                        i = first_index_at(b, close_t[jj])
                        if i < b["n"]:
                            fill = (i, b["ao"][i] if d > 0 else b["bo"][i])
                        break
            if fill is None:
                continue
            setups.append((fill[0], d, fill[1], stop, tp, a))
    setups.sort()
    trades, busy = [], -1
    for i, d, px, stop, tp, a in setups:
        if (i <= busy and not P["overlap"]) or P.get("_blocked", NO_NEWS)(t[i]):
            continue
        risk = (px - stop) * d
        if risk < 0.3 * a or (tp - px) * d <= 0:
            continue
        e_ = px * (1 + d * b.get("fee", 0.0))
        E = min(b["n"], i + 2 * 1440)                         # max hold: 2 days of trading minutes
        k2, x_, why = exit_lgr(b, i, d, e_, stop, tp, E)
        R = (x_ - e_) * d / risk
        trades.append(mk_trade(t[i], t[k2], d, e_, x_, why, (x_ / e_ - 1) * d, R, P["risk"] / 100 * R))
        busy = k2
    trades.sort(key=lambda x: x["t_out"]) if P["overlap"] else None
    return {"trades": trades}
