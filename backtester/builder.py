"""Strategy builder: strategies made from fixed building blocks (no coding), turned into a normal strategy file.

A strategy is described by a small JSON "spec" (see SPEC_DOC). The page edits the spec; this module checks it
(validate), describes it in plain English (english) and writes the Python file (generate / save). The file stores the
spec, so "Edit in builder" can open it again. Nothing typed by a user, or returned by an AI, is ever pasted into the
code: names go in as Python string literals, numbers are checked, and everything else comes from the fixed lists below.
"""
import ast
import copy
import hashlib
import json
import os
import re

from . import engine as E

VERSION = 1
TFS = [1, 5, 15, 30, 60, 240, 1440]
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_CONDITIONS = 8

# ── building blocks ─────────────────────────────────────────────────────────────────────────────────────────────
# param kinds: int / float / time ("HH:MM") / select
OPERANDS = {
    "price": {"label": "Price", "params": [{"key": "field", "label": "Price", "kind": "select", "default": "close",
                                            "options": ["close", "open", "high", "low"]}]},
    "ema": {"label": "EMA (exponential moving average)", "params": [{"key": "length", "label": "Length", "kind": "int", "default": 20, "min": 1, "max": 1000}]},
    "sma": {"label": "SMA (simple moving average)", "params": [{"key": "length", "label": "Length", "kind": "int", "default": 50, "min": 1, "max": 1000}]},
    "rsi": {"label": "RSI", "params": [{"key": "length", "label": "Length", "kind": "int", "default": 14, "min": 2, "max": 200}]},
    "vwap": {"label": "VWAP (restarts every day)", "params": []},
    "highest": {"label": "Highest high of the previous N candles", "params": [{"key": "length", "label": "N", "kind": "int", "default": 20, "min": 1, "max": 1000}]},
    "lowest": {"label": "Lowest low of the previous N candles", "params": [{"key": "length", "label": "N", "kind": "int", "default": 20, "min": 1, "max": 1000}]},
    "prev_day_high": {"label": "Previous day's high", "params": []},
    "prev_day_low": {"label": "Previous day's low", "params": []},
    "range_high": {"label": "High of today's time range", "params": [{"key": "from", "label": "From", "kind": "time", "default": "00:00"},
                                                                      {"key": "to", "label": "To", "kind": "time", "default": "07:00"}]},
    "range_low": {"label": "Low of today's time range", "params": [{"key": "from", "label": "From", "kind": "time", "default": "00:00"},
                                                                    {"key": "to", "label": "To", "kind": "time", "default": "07:00"}]},
    "number": {"label": "A number", "params": [{"key": "value", "label": "Value", "kind": "float", "default": 50, "min": -1e9, "max": 1e9}]},
}
OPS = {"crosses_above": "crosses above", "crosses_below": "crosses below", "above": "is above", "below": "is below"}
STOPS = {
    "atr": {"label": "x ATR(14) away from the entry", "value": 1.5},
    "percent": {"label": "% away from the entry", "value": 1.0},
    "candle": {"label": "Beyond the signal candle (its low for a buy, high for a sell)"},
    "swing": {"label": "Beyond the lowest low / highest high of the last N candles", "length": 10},
    "none": {"label": "No stop (each trade = 1x the account)"},
}
TARGETS = {
    "r": {"label": "x the stop distance (R)", "value": 2.0},
    "percent": {"label": "% away from the entry", "value": 1.0},
    "atr": {"label": "x ATR(14) away from the entry", "value": 3.0},
    "none": {"label": "No target"},
}
MIRROR_KIND = {"highest": "lowest", "lowest": "highest", "prev_day_high": "prev_day_low", "prev_day_low": "prev_day_high",
               "range_high": "range_low", "range_low": "range_high"}
MIRROR_OP = {"crosses_above": "crosses_below", "crosses_below": "crosses_above", "above": "below", "below": "above"}
MIRROR_FIELD = {"high": "low", "low": "high", "close": "close", "open": "open"}


def default_spec():
    return {"version": VERSION, "name": "My strategy", "tf": 15, "tz": "New York", "directions": "both",
            "buy": {"logic": "all", "conditions": [
                {"type": "compare", "left": {"kind": "ema", "length": 20}, "op": "crosses_above", "right": {"kind": "ema", "length": 50}}]},
            "sell": {"mode": "mirror", "logic": "all", "conditions": []},
            "when": {"from": "", "to": "", "days": [0, 1, 2, 3, 4], "max_per_day": 0},
            "stop": {"type": "atr", "value": 1.5, "length": 10},
            "target": {"type": "r", "value": 2.0},
            "exits": {"breakeven_r": 0, "close_at": "", "max_bars": 0, "opposite": True}}


EXAMPLES = {
    "EMA crossover": default_spec(),
    "RSI dip buy": {**default_spec(), "name": "RSI dip buy", "directions": "long",
                    "buy": {"logic": "all", "conditions": [
                        {"type": "compare", "left": {"kind": "rsi", "length": 14}, "op": "crosses_below", "right": {"kind": "number", "value": 30}},
                        {"type": "compare", "left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "sma", "length": 200}}]},
                    "exits": {"breakeven_r": 0, "close_at": "", "max_bars": 40, "opposite": False}},
    "First candle of the session": {**default_spec(), "name": "First 5-minute candle", "tf": 5,
                                    "buy": {"logic": "all", "conditions": [{"type": "candle", "color": "green", "heikin_ashi": False}]},
                                    "when": {"from": "09:30", "to": "09:35", "days": [0, 1, 2, 3, 4], "max_per_day": 1},
                                    "stop": {"type": "candle"}, "target": {"type": "r", "value": 10},
                                    "exits": {"breakeven_r": 0, "close_at": "15:55", "max_bars": 0, "opposite": False}},
    "Range breakout (pre-Europe)": {**default_spec(), "name": "Pre-Europe range breakout", "tz": "London",
                                    "buy": {"logic": "all", "conditions": [
                                        {"type": "compare", "left": {"kind": "price", "field": "close"}, "op": "crosses_above",
                                         "right": {"kind": "range_high", "from": "00:00", "to": "07:00"}}]},
                                    "when": {"from": "07:00", "to": "12:00", "days": [0, 1, 2, 3, 4], "max_per_day": 1},
                                    "stop": {"type": "atr", "value": 1.5}, "target": {"type": "r", "value": 2},
                                    "exits": {"breakeven_r": 1, "close_at": "20:00", "max_bars": 0, "opposite": False}},
    "Heikin Ashi + EMA": {**default_spec(), "name": "Heikin Ashi + 9 EMA",
                          "buy": {"logic": "all", "conditions": [
                              {"type": "candle", "color": "green", "heikin_ashi": True},
                              {"type": "compare", "left": {"kind": "price", "field": "close"}, "op": "above", "right": {"kind": "ema", "length": 9}}]},
                          "stop": {"type": "candle"}, "target": {"type": "r", "value": 2}},
}


def catalog():
    """Everything the page needs to draw the builder."""
    return {"operands": OPERANDS, "ops": OPS, "stops": STOPS, "targets": TARGETS, "tfs": TFS, "timezones": E.TIMEZONES,
            "days": DAY_NAMES, "max_conditions": MAX_CONDITIONS, "default": default_spec(), "examples": EXAMPLES}


# ── validation ──────────────────────────────────────────────────────────────────────────────────────────────────
class SpecError(ValueError):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _num(v, lo, hi, kind, where, errs):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        try:
            v = float(v)
        except (TypeError, ValueError):
            errs.append(f"{where}: needs a number")
            return None
    if kind == "int":
        if float(v) != int(v):
            errs.append(f"{where}: needs a whole number")
            return None
        v = int(v)
    else:
        v = float(v)
    if not lo <= v <= hi:
        errs.append(f"{where}: must be between {lo:g} and {hi:g}")
        return None
    return v


def _time(v, where, errs, allow_empty=False):
    v = "" if v is None else str(v).strip()
    if allow_empty and v == "":
        return ""
    if re.match(r"^\d:[0-5]\d$", v):
        v = "0" + v
    if not TIME_RE.match(v):
        errs.append(f"{where}: use a time like 09:30")
        return None
    return v


def _operand(o, where, errs):
    if not isinstance(o, dict) or o.get("kind") not in OPERANDS:
        errs.append(f"{where}: pick one of: {', '.join(OPERANDS)}")
        return None
    out = {"kind": o["kind"]}
    for prm in OPERANDS[o["kind"]]["params"]:
        v = o.get(prm["key"], prm["default"])
        w = f"{where} {prm['label'].lower()}"
        if prm["kind"] in ("int", "float"):
            v = _num(v, prm["min"], prm["max"], prm["kind"], w, errs)
        elif prm["kind"] == "time":
            v = _time(v, w, errs)
        elif prm["kind"] == "select":
            if v not in prm["options"]:
                errs.append(f"{w}: pick one of {', '.join(prm['options'])}")
                v = None
        out[prm["key"]] = v
    if o["kind"] in ("range_high", "range_low") and out.get("from") and out.get("from") == out.get("to"):
        errs.append(f"{where}: the range needs a start and an end that differ")
    return out


def _conditions(block, where, errs, need):
    if not isinstance(block, dict):
        errs.append(f"{where}: missing")
        return {"logic": "all", "conditions": []}
    logic = block.get("logic", "all")
    if logic not in ("all", "any"):
        errs.append(f"{where}: logic must be all or any")
    conds = block.get("conditions") or []
    if not isinstance(conds, list):
        errs.append(f"{where}: conditions must be a list")
        conds = []
    if need and not conds:
        errs.append(f"{where}: add at least one condition")
    if len(conds) > MAX_CONDITIONS:
        errs.append(f"{where}: at most {MAX_CONDITIONS} conditions")
    out = []
    for n, c in enumerate(conds[:MAX_CONDITIONS], 1):
        w = f"{where} condition {n}"
        if not isinstance(c, dict):
            errs.append(f"{w}: not a condition")
            continue
        if c.get("type") == "candle":
            if c.get("color") not in ("green", "red"):
                errs.append(f"{w}: colour must be green or red")
            out.append({"type": "candle", "color": c.get("color"), "heikin_ashi": bool(c.get("heikin_ashi"))})
        elif c.get("type", "compare") == "compare":
            left = _operand(c.get("left"), f"{w} left side", errs)
            right = _operand(c.get("right"), f"{w} right side", errs)
            if c.get("op") not in OPS:
                errs.append(f"{w}: the comparison must be one of: {', '.join(OPS)}")
            if left and left["kind"] == "number":
                errs.append(f"{w}: put the number on the right side")
            if left and right and left == right:
                errs.append(f"{w}: both sides are the same")
            out.append({"type": "compare", "left": left, "op": c.get("op"), "right": right})
        else:
            errs.append(f"{w}: type must be compare or candle")
    return {"logic": logic, "conditions": out}


def validate(spec):
    """-> a clean copy of the spec, or raises SpecError with every problem found (in plain words)."""
    errs = []
    if not isinstance(spec, dict):
        raise SpecError(["the strategy must be a JSON object"])
    s = {"version": VERSION}
    name = spec.get("name", "")
    name = re.sub(r"[\x00-\x1f\x7f]", " ", str(name)).strip()
    if not name:
        errs.append("give the strategy a name")
    if len(name) > 60:
        errs.append("the name can be at most 60 characters")
    s["name"] = name[:60]
    s["tf"] = spec.get("tf", 15)
    if s["tf"] not in TFS:
        try:
            s["tf"] = int(s["tf"])
        except (TypeError, ValueError):
            pass
        if s["tf"] not in TFS:
            errs.append(f"candle minutes must be one of {', '.join(map(str, TFS))}")
    s["tz"] = spec.get("tz", "New York")
    if s["tz"] not in E.TIMEZONES:
        errs.append(f"time zone must be one of: {', '.join(E.TIMEZONES)}")
    s["directions"] = spec.get("directions", "both")
    if s["directions"] not in ("both", "long", "short"):
        errs.append("directions must be both, long or short")
    s["buy"] = _conditions(spec.get("buy"), "Buy rules", errs, need=True)
    sell = spec.get("sell") or {"mode": "mirror"}
    mode = sell.get("mode", "mirror") if isinstance(sell, dict) else None
    if mode not in ("mirror", "custom"):
        errs.append("sell rules: mode must be mirror or custom")
        mode = "mirror"
    s["sell"] = {"mode": mode, **(_conditions(sell, "Sell rules", errs, need=True) if mode == "custom"
                                  else {"logic": "all", "conditions": []})}
    w = spec.get("when") or {}
    days = w.get("days", [0, 1, 2, 3, 4])
    if not isinstance(days, list) or not days or any(d not in range(7) for d in days):
        errs.append("pick at least one weekday (0 = Monday ... 6 = Sunday)")
        days = [0, 1, 2, 3, 4]
    s["when"] = {"from": _time(w.get("from", ""), "Trade from", errs, True), "to": _time(w.get("to", ""), "Trade until", errs, True),
                 "days": sorted(set(days)), "max_per_day": _num(w.get("max_per_day", 0), 0, 100, "int", "Max trades a day", errs)}
    if bool(s["when"]["from"]) != bool(s["when"]["to"]):
        errs.append("set both 'trade from' and 'trade until', or neither")
    if s["when"]["from"] and s["when"]["from"] == s["when"]["to"]:
        errs.append("'trade from' and 'trade until' must differ")
    st = spec.get("stop") or {}
    s["stop"] = {"type": st.get("type", "atr")}
    if s["stop"]["type"] not in STOPS:
        errs.append(f"stop must be one of: {', '.join(STOPS)}")
    elif s["stop"]["type"] in ("atr", "percent"):
        s["stop"]["value"] = _num(st.get("value", STOPS[s["stop"]["type"]]["value"]), 0.01, 100, "float", "Stop", errs)
    elif s["stop"]["type"] == "swing":
        s["stop"]["length"] = _num(st.get("length", 10), 1, 500, "int", "Stop: N candles", errs)
    tg = spec.get("target") or {}
    s["target"] = {"type": tg.get("type", "r")}
    if s["target"]["type"] not in TARGETS:
        errs.append(f"target must be one of: {', '.join(TARGETS)}")
    elif s["target"]["type"] != "none":
        s["target"]["value"] = _num(tg.get("value", TARGETS[s["target"]["type"]]["value"]), 0.01, 1000, "float", "Target", errs)
    if s["target"]["type"] == "r" and s["stop"]["type"] == "none":
        errs.append("a target in R needs a stop (R = the stop distance)")
    ex = spec.get("exits") or {}
    s["exits"] = {"breakeven_r": _num(ex.get("breakeven_r", 0), 0, 100, "float", "Breakeven", errs),
                  "close_at": _time(ex.get("close_at", ""), "Close at", errs, True),
                  "max_bars": _num(ex.get("max_bars", 0), 0, 100000, "int", "Close after N candles", errs),
                  "opposite": bool(ex.get("opposite", True))}
    if s["exits"]["breakeven_r"] and s["stop"]["type"] == "none":
        errs.append("breakeven needs a stop")
    if errs:
        raise SpecError(errs)
    return s


# ── mirror and English ──────────────────────────────────────────────────────────────────────────────────────────
def _mirror_operand(o, other):
    o = dict(o)
    if o["kind"] in MIRROR_KIND:
        o["kind"] = MIRROR_KIND[o["kind"]]
    if o["kind"] == "price":
        o["field"] = MIRROR_FIELD[o["field"]]
    if o["kind"] == "number" and other and other["kind"] == "rsi":
        o["flip100"] = True                                   # RSI below 30 <-> RSI above 70
    return o


def mirror(block):
    out = []
    for c in block["conditions"]:
        if c["type"] == "candle":
            out.append({**c, "color": "red" if c["color"] == "green" else "green"})
        else:
            out.append({**c, "op": MIRROR_OP[c["op"]], "left": _mirror_operand(c["left"], c["right"]),
                        "right": _mirror_operand(c["right"], c["left"])})
    return {"logic": block["logic"], "conditions": out}


def _say(o):
    k = o["kind"]
    if k == "price":
        return f"the {o['field']}"
    if k in ("ema", "sma"):
        return f"the {o['length']} {k.upper()}"
    if k == "rsi":
        return f"the RSI({o['length']})"
    if k == "vwap":
        return "the VWAP"
    if k == "highest":
        return f"the highest high of the previous {o['length']} candles"
    if k == "lowest":
        return f"the lowest low of the previous {o['length']} candles"
    if k == "prev_day_high":
        return "the previous day's high"
    if k == "prev_day_low":
        return "the previous day's low"
    if k == "range_high":
        return f"the high of today's {o['from']}-{o['to']} range"
    if k == "range_low":
        return f"the low of today's {o['from']}-{o['to']} range"
    v = 100 - o["value"] if o.get("flip100") else o["value"]
    return f"{v:g}"


def _say_cond(c):
    if c["type"] == "candle":
        return f"the {'Heikin Ashi ' if c['heikin_ashi'] else ''}candle closes {c['color']}"
    return f"{_say(c['left'])} {OPS[c['op']]} {_say(c['right'])}"


def _say_block(b):
    return (" and " if b["logic"] == "all" else " or ").join(_say_cond(c) for c in b["conditions"])


def english(spec):
    """Plain-English description, one sentence per line."""
    s = spec
    sell = mirror(s["buy"]) if s["sell"]["mode"] == "mirror" else s["sell"]
    out = [f"Uses {s['tf'] if s['tf'] < 60 else s['tf'] // 60}-{'minute' if s['tf'] < 60 else 'hour' if s['tf'] < 1440 else 'day'}"
           f" candles; times are {s['tz']} time." if s["tf"] != 1440 else f"Uses daily candles; times are {s['tz']} time."]
    if s["directions"] in ("both", "long"):
        out.append(f"Buy when {_say_block(s['buy'])}.")
    if s["directions"] in ("both", "short"):
        out.append(f"Sell short when {_say_block(sell)}.")
    w = s["when"]
    parts = []
    if w["from"]:
        parts.append(f"only on candles closing after {w['from']} and up to {w['to']}")
    if w["days"] == [0, 1, 2, 3, 4]:
        parts.append("Monday to Friday")
    elif w["days"] != list(range(7)):
        parts.append("on " + ", ".join(DAY_NAMES[d] for d in w["days"]))
    if w["max_per_day"]:
        parts.append(f"at most {w['max_per_day']} trade{'s' if w['max_per_day'] > 1 else ''} a day")
    if parts:
        out.append("New trades: " + ", ".join(parts) + ".")
    st, tg = s["stop"], s["target"]
    stop = {"atr": lambda: f"{st['value']:g} x ATR(14) from the entry", "percent": lambda: f"{st['value']:g}% from the entry",
            "candle": lambda: "beyond the signal candle", "swing": lambda: f"beyond the extreme of the last {st['length']} candles",
            "none": lambda: "none (each trade is 1x the account)"}[st["type"]]()
    tgt = {"r": lambda: f"{tg['value']:g}R ({tg['value']:g} x the stop distance)", "percent": lambda: f"{tg['value']:g}% from the entry",
           "atr": lambda: f"{tg['value']:g} x ATR(14) from the entry", "none": lambda: "none"}[tg["type"]]()
    out.append(f"Stop: {stop}. Target: {tgt}.")
    ex = s["exits"]
    if ex["breakeven_r"]:
        out.append(f"The stop moves to the entry price once the trade is {ex['breakeven_r']:g}R in profit.")
    if ex["close_at"]:
        out.append(f"Trades still open at {ex['close_at']} are closed.")
    if ex["max_bars"]:
        out.append(f"Trades are closed after {ex['max_bars']} candles.")
    if ex["opposite"]:
        out.append("An opposite signal closes the trade" + (" and turns it around." if s["directions"] == "both" else "."))
    return out


# ── code generation ─────────────────────────────────────────────────────────────────────────────────────────────
HASH_TAG = "# builder-hash: "


class _Gen:
    def __init__(self, spec):
        self.s = spec
        self.params = []
        self.keys = set()
        self.ha = False
        self.warm = 50

    def param(self, key, label, default, extra, group):
        while key in self.keys:
            key += "_"
        self.keys.add(key)
        self.params.append(f"        bt.p({key!r}, {label!r}, {default!r}{extra}, group={group!r}),")
        return key

    def operand_params(self, o, prefix, label, group):
        """Give each number of an operand a setting key (stored on the operand as _keys)."""
        o["_keys"] = {}
        for prm in OPERANDS[o["kind"]]["params"]:
            if prm["kind"] == "select":
                continue
            what = {"length": f"{OPERANDS[o['kind']]['label'].split(' (')[0]} length" if o["kind"] in ("ema", "sma", "rsi") else "N candles",
                    "value": "number", "from": "range from (HH:MM)", "to": "range to (HH:MM)"}[prm["key"]]
            extra = (f", min={prm['min']}, max={prm['max']}" if prm["kind"] == "int" else
                     ", step=0.1" if prm["kind"] == "float" else "")
            o["_keys"][prm["key"]] = self.param(f"{prefix}_{prm['key']}", f"{label}: {what}", o[prm["key"]], extra, group)
            if prm["key"] == "length":
                self.warm = max(self.warm, int(o["length"]))

    def expr(self, o, j):
        k = o["kind"]
        K = o.get("_keys", {})
        if k == "price":
            return f"c.{o['field']}[{j}]"
        if k in ("ema", "sma", "rsi"):
            return f"c.{k}(P[{K['length']!r}])[{j}]"
        if k == "vwap":
            return f"c.vwap(TZ)[{j}]"
        if k in ("highest", "lowest"):
            return f"c.{k}(P[{K['length']!r}])[{j} - 1]"
        if k in ("prev_day_high", "prev_day_low"):
            return f"c.{k}(TZ)[{j}]"
        if k in ("range_high", "range_low"):
            return f"c.{k}(P[{K['from']!r}], P[{K['to']!r}], TZ)[{j}]"
        return f"(100 - P[{K['value']!r}])" if o.get("flip100") else f"P[{K['value']!r}]"

    def cond(self, c):
        if c["type"] == "candle":
            if c["heikin_ashi"]:
                self.ha = True
                return f"ha_close[i] {'>' if c['color'] == 'green' else '<'} ha_open[i]"
            return f"c.close[i] {'>' if c['color'] == 'green' else '<'} c.open[i]"
        L, R, op = c["left"], c["right"], c["op"]
        if op in ("crosses_above", "crosses_below"):
            fn = "cross_up" if op == "crosses_above" else "cross_down"
            return f"bt.{fn}({self.expr(L, 'i - 1')}, {self.expr(L, 'i')}, {self.expr(R, 'i - 1')}, {self.expr(R, 'i')})"
        return f"bt.{'gt' if op == 'above' else 'lt'}({self.expr(L, 'i')}, {self.expr(R, 'i')})"

    def rules_fn(self, name, block, comment):
        lines = [f"def {name}(P, c, i):", f'    """{comment}"""']
        self.ha = False
        body = [self.cond(c) for c in block["conditions"]]
        if self.ha:
            lines.append("    ha_open, ha_close = c.heikin_ashi()")
        join = "all" if block["logic"] == "all" else "any"
        lines.append(f"    return {join}([")
        lines += [f"        {b}," for b in body]
        lines.append("    ])")
        return "\n".join(lines)


def _comment(text):
    return re.sub(r"[\x00-\x1f\x7f]", " ", text)


def generate(spec):
    """Spec (validated) -> the Python source of the strategy file."""
    s = copy.deepcopy(validate(spec))
    g = _Gen(s)
    g.param("tf", "Candle minutes", s["tf"], f", options={TFS!r}", "Signal")
    for n, c in enumerate(s["buy"]["conditions"], 1):
        if c["type"] == "compare":
            for side in ("left", "right"):
                g.operand_params(c[side], f"buy{n}_{side}", f"Buy rule {n} ({side})", "Buy rules")
    if s["sell"]["mode"] == "mirror":
        sell = mirror(s["buy"])
    else:
        sell = s["sell"]
        for n, c in enumerate(sell["conditions"], 1):
            if c["type"] == "compare":
                for side in ("left", "right"):
                    g.operand_params(c[side], f"sell{n}_{side}", f"Sell rule {n} ({side})", "Sell rules")
    w, st, tg, ex = s["when"], s["stop"], s["target"], s["exits"]
    if w["from"]:
        g.param("trade_from", "Trade on candles closing after (HH:MM)", w["from"], "", "When to trade")
        g.param("trade_to", "...and up to (HH:MM)", w["to"], "", "When to trade")
    g.param("max_per_day", "Max new trades a day (0 = no limit)", w["max_per_day"], ", min=0, max=100", "When to trade")
    if st["type"] in ("atr", "percent"):
        g.param("stop_value", "Stop (x ATR 14)" if st["type"] == "atr" else "Stop (% from the entry)", st["value"], ", min=0.01, max=100, step=0.1", "Exits")
    if st["type"] == "swing":
        g.param("stop_length", "Stop beyond the extreme of the last N candles", st["length"], ", min=1, max=500", "Exits")
        g.warm = max(g.warm, st["length"])
    if tg["type"] != "none":
        lab = {"r": "Target (x the stop, R)", "percent": "Target (% from the entry)", "atr": "Target (x ATR 14)"}[tg["type"]]
        g.param("target_value", lab, tg["value"], ", min=0.01, max=1000, step=0.1", "Exits")
    if st["type"] != "none":
        g.param("breakeven_r", "Breakeven once x R in profit (0 = off)", ex["breakeven_r"], ", min=0, max=100, step=0.1", "Exits")
    g.param("close_at", "Close open trades at (HH:MM, empty = off)", ex["close_at"], "", "Exits")
    g.param("max_bars", "Close after N candles (0 = off)", ex["max_bars"], ", min=0, max=100000", "Exits")
    g.param("opposite", "An opposite signal closes the trade", ex["opposite"], "", "Exits")
    if st["type"] == "none":
        g.param("size", "Trade size (x the account)", 1.0, ", min=0.01, max=100, step=0.1", "Size")
    g.param("longs", "Take buys (longs)", s["directions"] in ("both", "long"), "", "Direction")
    g.param("shorts", "Take sells (shorts)", s["directions"] in ("both", "short"), "", "Direction")

    buy_fn = g.rules_fn("buy_rules", s["buy"], "True when every buy rule is met." if s["buy"]["logic"] == "all" else "True when any buy rule is met.")
    sell_fn = g.rules_fn("sell_rules", sell, ("The buy rules turned around (mirror)." if s["sell"]["mode"] == "mirror" else "The sell rules.")
                         + (" True when every rule is met." if sell["logic"] == "all" else " True when any rule is met."))

    def order(side):
        d = 1 if side == "Buy" else -1
        a = []
        sign = "-" if d > 0 else "+"
        if st["type"] == "atr":
            a.append(f"stop=c.close[i] {sign} P['stop_value'] * c.atr(14)[i]")
        elif st["type"] == "percent":
            a.append("stop_pct=P['stop_value']")
        elif st["type"] == "candle":
            a.append(f"stop=c.{'low' if d > 0 else 'high'}[i]")
        elif st["type"] == "swing":
            a.append(f"stop=c.{'lowest' if d > 0 else 'highest'}(P['stop_length'])[i]")
        else:
            a.append("size=P['size']")
        tsign = "+" if d > 0 else "-"
        if tg["type"] == "r":
            a.append("target_r=P['target_value']")
        elif tg["type"] == "percent":
            a.append(f"target=c.close[i] * (1 {tsign} P['target_value'] / 100)")
        elif tg["type"] == "atr":
            a.append(f"target=c.close[i] {tsign} P['target_value'] * c.atr(14)[i]")
        if st["type"] != "none":
            a.append("breakeven_r=P['breakeven_r'] or None")
        a.append("max_bars=P['max_bars'] or None")
        return f"bt.{side}({', '.join(a)})"

    lines_en = english(s)
    window = ("\n                 and bt.in_window(c.minute_of_day(i, TZ), P['trade_from'], P['trade_to'])" if w["from"] else "")
    code = f'''"""Made with the Strategy builder of Open Backtester. Edit it with "Edit in builder" on the page.

If you change this file by hand, the builder will not overwrite it any more (your edits are kept); you can then
keep working on it as a normal strategy file. See strategies/README.md.
"""
{HASH_TAG}
import json

from backtester import api as bt

{chr(10).join("# " + _comment(x) for x in lines_en)}

BUILDER_SPEC = json.loads({json.dumps(spec_for_file(s), sort_keys=True)!r})
TZ = {s["tz"]!r}
DAYS = {w["days"]!r}                       # 0 = Monday ... 6 = Sunday

STRATEGY = {{
    "name": {s["name"]!r},
    "about": {" ".join(lines_en[1:])!r},
    "params": [
{chr(10).join(g.params)}
    ],
    "warmup": {g.warm},
}}


{buy_fn}


{sell_fn}


def signal(P, c, i):
    pos = c.position
    day = c.day(i, TZ)
    if c.state.get("day") != day:                       # a new day: reset the trade counter
        c.state["day"], c.state["entries"] = day, 0
    if pos is not None and P["close_at"] and bt.time_reached(pos.entry_time, c, i, P["close_at"], TZ):
        return bt.Close(why="close time")
    can_enter = (c.clock(i, TZ)[2] in DAYS{window}
                 and not (P["max_per_day"] and c.state["entries"] >= P["max_per_day"]))
    buy = P["longs"] and buy_rules(P, c, i)
    sell = P["shorts"] and sell_rules(P, c, i)
    if pos is not None:                                 # in a trade: only an opposite signal matters
        opposite = sell_rules(P, c, i) if pos.is_long else buy_rules(P, c, i)
        if not (P["opposite"] and opposite):
            return None
        if not (can_enter and (sell if pos.is_long else buy)):
            return bt.Close(why="opposite signal")      # close; turning around isn't allowed now
    elif not can_enter:
        return None
    if buy and (pos is None or pos.is_short):
        c.state["entries"] += 1
        return {order("Buy")}
    if sell and (pos is None or pos.is_long):
        c.state["entries"] += 1
        return {order("Sell")}
    return None
'''
    return _seal(code)


def spec_for_file(s):
    """The spec as stored in the file (without internal keys)."""
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if not k.startswith("_") and k != "flip100"}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return clean(s)


def _digest(text):
    body = re.sub(r"^" + re.escape(HASH_TAG) + r"[0-9a-f]*$", HASH_TAG.rstrip(), text.replace("\r\n", "\n"), count=1, flags=re.M)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _seal(code):
    code = code.replace(HASH_TAG + "\n", HASH_TAG.rstrip() + "\n", 1)
    return code.replace(HASH_TAG.rstrip() + "\n", HASH_TAG + _digest(code) + "\n", 1)


# ── files ───────────────────────────────────────────────────────────────────────────────────────────────────────
def file_status(path):
    """'builder' (made by the builder, unchanged), 'edited' (made by the builder, changed by hand) or None."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    m = re.search(r"^" + re.escape(HASH_TAG) + r"([0-9a-f]+)$", text, flags=re.M)
    if not m or "BUILDER_SPEC" not in text:
        return None
    return "builder" if m.group(1) == _digest(text) else "edited"


def read_spec(path):
    """The spec stored in a builder file, read WITHOUT running the file."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "BUILDER_SPEC" for t in node.targets)
                and isinstance(node.value, ast.Call) and node.value.args and isinstance(node.value.args[0], ast.Constant)):
            return json.loads(node.value.args[0].value)
    raise ValueError("this strategy was not made with the builder")


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")[:50] or "my_strategy"
    return "s_" + s if s[0].isdigit() else s


def save(spec, file_id=None, overwrite=False):
    """Write strategies/<file_id>.py. Returns (id, path). Never overwrites a hand-written or hand-edited file."""
    code = generate(spec)
    fid = slug(file_id or validate(spec)["name"])
    if not E.ID_RE.match(fid):
        raise ValueError("file names may only use letters, digits and _")
    os.makedirs(E.STRAT_DIR, exist_ok=True)
    path = os.path.join(E.STRAT_DIR, fid + ".py")
    if os.path.exists(path):
        st = file_status(path)
        if st is None:
            raise FileExistsError(f"strategies/{fid}.py is a hand-written strategy - pick another name")
        if st == "edited":
            raise FileExistsError(f"strategies/{fid}.py was changed by hand since the builder made it, so the builder won't "
                                  f"overwrite it - save under another name")
        if not overwrite:
            raise FileExistsError(f"EXISTS:strategies/{fid}.py already exists")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(code)
    os.replace(tmp, path)
    return fid, path


SPEC_DOC = """A strategy is one JSON object:
{
 "name": "short name",                     (text, max 60 characters)
 "tf": 15,                                  candle minutes: 1, 5, 15, 30, 60, 240 or 1440 (daily)
 "tz": "New York",                          clock for all times: New York, London, Frankfurt, Tokyo, Hong Kong, Sydney, UTC
 "directions": "both",                      "both", "long" (buys only) or "short" (sells only)
 "buy":  {"logic": "all", "conditions": [CONDITION, ...]},      "all" = every condition, "any" = at least one (1-8 conditions)
 "sell": {"mode": "mirror"}                 the buy rules turned around (crosses above <-> below, high <-> low,
                                            RSI below 30 <-> above 70, green <-> red), or
         {"mode": "custom", "logic": "all", "conditions": [CONDITION, ...]}
 "when": {"from": "09:30", "to": "16:00",   new trades only on candles CLOSING after "from" and up to "to" ("" = any time;
                                            from > to wraps midnight); a candle closes at its start + tf minutes
          "days": [0,1,2,3,4],              weekdays allowed for new trades, 0 = Monday ... 6 = Sunday
          "max_per_day": 0},                max new trades a day, 0 = no limit
 "stop":   {"type": "atr", "value": 1.5}    atr (value x ATR14 from the close) | percent (value %) | candle (the signal
                                            candle's low / high) | swing ("length": N, lowest low / highest high of the last
                                            N candles) | none
 "target": {"type": "r", "value": 2}        r (value x the stop distance) | percent | atr | none
 "exits":  {"breakeven_r": 0,               move the stop to the entry once this many R in profit (0 = off)
            "close_at": "",                 close trades still open at this time ("" = off)
            "max_bars": 0,                  close after N candles (0 = off)
            "opposite": true}               an opposite signal closes the trade (and reverses it if both directions)
}
CONDITION is either
 {"type": "candle", "color": "green" | "red", "heikin_ashi": false}
 or {"type": "compare", "left": VALUE, "op": OP, "right": VALUE}
   OP: "crosses_above" | "crosses_below" | "above" | "below"     (checked on the candle that just closed)
   VALUE (left may not be a number):
     {"kind": "price", "field": "close" | "open" | "high" | "low"}
     {"kind": "ema", "length": 20}   {"kind": "sma", "length": 50}   {"kind": "rsi", "length": 14}
     {"kind": "vwap"}                                              restarts every day (in tz)
     {"kind": "highest", "length": 20}  {"kind": "lowest", "length": 20}   of the PREVIOUS N candles (not the current one)
     {"kind": "prev_day_high"}  {"kind": "prev_day_low"}            the previous day's high / low (days in tz)
     {"kind": "range_high", "from": "00:00", "to": "07:00"}  {"kind": "range_low", ...}   high / low of that time range
                                                                   today; only known once the range has ended
     {"kind": "number", "value": 30}
Orders fill at the next minute's real price. Stops and targets are checked on every 1-minute bar."""
