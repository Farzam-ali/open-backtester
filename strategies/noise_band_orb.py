"""Noise band ORB (opening range breakout) - built-in example strategy (full mode: run(P, data))."""
from backtester.api import *  # noqa: F401,F403

STRATEGY = {
    "name": "Noise band ORB (opening range breakout)", "res": "1m",
    "about": "Opening range (first 15 min of the session) + noise band (avg distance from the open, last N days) + VWAP. Default = New York "
             "09:30-16:00, checks 10:00-14:00 every 10 min, exit 15:45. Other markets: set their session (e.g. DAX: Frankfurt 0900-1730; "
             "gold: New York 0820-1700; crypto: UTC 0000-0000 with weekends). Size = x the account (CFD / shares, no options).",
    "params": [
        p("session_tz", "Session time zone", "New York", "select", options=TIMEZONES, group="Session"),
        p("session_open", "Session opens (HHMM)", 930, min=0, max=2359, group="Session"),
        p("session_close", "Session closes (HHMM)", 1600, min=0, max=2359, group="Session"),
        p("weekends", "Trade weekends", "auto", "select", options=["auto", "yes", "no"], group="Session"),
        p("or_minutes", "Opening range (minutes)", 15, min=1, max=120, group="Signal"),
        p("noise_days", "Noise band days", 20, min=2, max=60, group="Signal"),
        p("noise_mult", "Noise band multiplier", 1.25, min=0.1, max=5, step=0.05, group="Signal"),
        p("atr_mode", "ATR type", "daily", "select", options=["daily", "1-minute"], group="Signal"),
        p("atr_days", "ATR days", 5, min=1, max=30, group="Signal"),
        p("k_or", "Break the range by x ATR", 0.3, min=0, max=5, step=0.05, group="Signal"),
        p("use_band", "Require the noise band", True, "bool", group="Signal"),
        p("use_vwap", "Require VWAP", True, "bool", group="Signal"),
        p("first_check", "First check (HHMM, session time)", 1000, min=0, max=2359, group="Session"),
        p("last_check", "Last check (HHMM)", 1400, min=0, max=2359, group="Session"),
        p("every", "Check every N minutes", 10, min=1, max=120, group="Session"),
        p("exit_at", "Exit at (HHMM)", 1545, min=0, max=2359, group="Session"),
        p("chart_tf", "Judge exits on N-minute closes", 1, "select", options=[1, 5], group="Exits"),
        p("trail_atr", "Trail starts after x ATR", 4.0, min=0.1, max=50, step=0.5, group="Exits"),
        p("giveback", "Give back % of best move", 50, min=1, max=100, group="Exits"),
        p("stop_atr", "Emergency stop x ATR", 10.0, min=0.1, max=50, step=0.5, group="Exits"),
        p("leverage", "Position size (x account)", 1.0, min=0.1, max=20, step=0.5, group="Size"),
    ] + SIDES,
}


def run(P, b):
    t, mo, mh, ml, mc, v = b["t"], b["mo"], b["mh"], b["ml"], b["mc"], b["v"]
    tz = P["session_tz"]
    o_min = hhmm_min(P["session_open"])
    SL = (hhmm_min(P["session_close"]) - o_min) % 1440 or 1440         # session length in minutes
    wk = P["weekends"] == "yes" or (P["weekends"] == "auto" and is_crypto(b["sym"]))
    rel = lambda hhmm: (hhmm_min(hhmm) - o_min) % 1440                  # HHMM -> minutes after the session open
    # session minutes per day (a day = one session, starting at the session open in its time zone)
    days = {}
    for i in range(b["n"]):
        loc = t[i] + tz_offset(t[i], tz) - o_min * MIN
        d = loc // DAY
        m = (loc % DAY) // MIN
        if m < SL and (wk or (d + 3) % 7 < 5):
            days.setdefault(d, {})[m] = i
    keys = sorted(k for k, x in days.items() if len(x) >= 0.75 * SL)
    st = []
    prev_c = None
    for k in keys:
        g = days[k]
        idx = [g[m] for m in sorted(g)]
        o, c = mo[idx[0]], mc[idx[-1]]
        hi = max(mh[i] for i in idx)
        lo = min(ml[i] for i in idx)
        tr = hi - lo if prev_c is None else max(hi, prev_c) - min(lo, prev_c)
        mtr, pc = 0.0, mo[idx[0]]
        for i in idx:
            mtr += max(mh[i], pc) - min(ml[i], pc)
            pc = mc[i]
        dev = [None] * SL
        for m, i in g.items():
            dev[m] = abs(mc[i] / o - 1)
        st.append({"day": k, "o": o, "c": c, "prev_c": prev_c, "tr": tr, "mtr": mtr / len(idx), "dev": dev})
        prev_c = c
    nd, ad, tf = int(P["noise_days"]), int(P["atr_days"]), int(P["chart_tf"])
    or_end, k_or = int(P["or_minutes"]), P["k_or"]
    first, last, every = rel(P["first_check"]), rel(P["last_check"]), int(P["every"])
    exit_mi = rel(P["exit_at"]) or SL
    checks = [c for c in range(max(first, 1), min(last, SL) + 1, every)]
    trades = []
    for j in range(max(nd, ad) + 1, len(st)):
        s, g = st[j], days[st[j]["day"]]
        sig = {}
        for c_ in checks:                                   # noise band only where it is checked
            m = c_ - 1
            vals = [p["dev"][m] for p in st[j - nd:j] if p["dev"][m] is not None]
            sig[m] = sum(vals) / len(vals) * P["noise_mult"] if vals else None
        atr = (sum(p["tr"] for p in st[j - ad:j]) if P["atr_mode"] == "daily" else sum(p["mtr"] for p in st[j - ad:j])) / ad
        up_ref, lo_ref = max(s["o"], s["prev_c"]), min(s["o"], s["prev_c"])
        orm = [g[m] for m in range(or_end) if m in g]
        if len(orm) < or_end - 2:
            continue
        orh, orl = max(mh[i] for i in orm), min(ml[i] for i in orm)
        # VWAP from tf-minute candles (as a chart of that timeframe sees it)
        vw, pv, vv = {}, 0.0, 0.0
        bucket = None
        for m in sorted(g):
            i = g[m]
            bk = m // tf
            if bk != bucket:
                if bucket is not None:
                    pv += (bh + bl + bc) / 3 * bv
                    vv += bv
                bucket, bh, bl, bc, bv = bk, mh[i], ml[i], mc[i], (v[i] if v[i] > 0 else 1.0)
            else:
                bh, bl, bc, bv = max(bh, mh[i]), min(bl, ml[i]), mc[i], bv + (v[i] if v[i] > 0 else 1.0)
            vw[m] = (pv + (bh + bl + bc) / 3 * bv) / (vv + bv)
        entry = None
        for chk in checks:
            m = chk - 1
            if m not in g or sig.get(m) is None or m < or_end - 1:
                continue
            if P.get("_blocked", NO_NEWS)(t[g[m]] + MIN):
                continue
            c = mc[g[m]]
            if P["longs"] and c > orh + k_or * atr and (not P["use_band"] or c > up_ref * (1 + sig[m])) and (not P["use_vwap"] or c > vw[m]):
                entry = (m, 1, c)
                break
            if P["shorts"] and c < orl - k_or * atr and (not P["use_band"] or c < lo_ref * (1 - sig[m])) and (not P["use_vwap"] or c < vw[m]):
                entry = (m, -1, c)
                break
        if entry is None:
            continue
        m0, d, ref = entry
        best, exit_m, why = 0.0, None, "time"
        for m in sorted(x for x in g if x > m0):
            if (m + 1) % tf:
                continue
            if m >= exit_mi:
                break
            mv = (mc[g[m]] - ref) * d
            best = max(best, mv)
            if mv <= -P["stop_atr"] * atr:
                exit_m, why = m, "stop"
                break
            if best >= P["trail_atr"] * atr and mv <= best * (1 - P["giveback"] / 100):
                exit_m, why = m, "trail"
                break
        nx_in = m0 + 1
        nx_out = exit_m + 1 if exit_m is not None else exit_mi
        if nx_in not in g:
            continue
        e_ = entry_price(b, g[nx_in], d)
        if nx_out in g:
            x_, i_out = exit_open(b, g[nx_out], d), g[nx_out]
        else:                                               # exit time = session end (or a missing minute): last close
            before = [m for m in g if m < nx_out]
            if not before:
                continue
            i_out = g[max(before)]
            x_ = exit_close(b, i_out, d)
        ret = (x_ / e_ - 1) * d
        trades.append(mk_trade(t[g[nx_in]], t[i_out], d, e_, x_, why, ret, None, P["leverage"] * ret))
    return {"trades": trades}
