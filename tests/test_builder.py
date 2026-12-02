"""Strategy builder and AI helper. Run with:  python -m unittest discover -s tests -v"""
import copy
import itertools
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtester import ai as AI  # noqa: E402
from backtester import builder as B  # noqa: E402
from backtester import engine as E  # noqa: E402
from test_backtester import TempFolders  # noqa: E402


def spec(**kw):
    s = copy.deepcopy(B.default_spec())
    s.update(kw)
    return s


class TestSpec(unittest.TestCase):
    def test_examples_and_default_are_valid(self):
        for name, s in {"default": B.default_spec(), **B.EXAMPLES}.items():
            with self.subTest(example=name):
                B.validate(s)
                compile(B.generate(s), name, "exec")

    def test_errors_are_plain_and_complete(self):
        bad = spec(name="", tf=7, tz="Mars")
        bad["buy"]["conditions"] = [{"type": "compare", "left": {"kind": "number", "value": 3}, "op": "crosses_above",
                                     "right": {"kind": "ema", "length": 0}}]
        bad["stop"] = {"type": "none"}
        bad["exits"]["close_at"] = "25:00"
        with self.assertRaises(B.SpecError) as cm:
            B.validate(bad)
        text = " | ".join(cm.exception.errors)
        for part in ("name", "candle minutes", "time zone", "number on the right", "between 1 and 1000",
                     "needs a stop", "time like 09:30"):
            self.assertIn(part, text)

    def test_mirror(self):
        s = spec()
        s["buy"]["conditions"] = [
            {"type": "compare", "left": {"kind": "rsi", "length": 14}, "op": "crosses_below", "right": {"kind": "number", "value": 30}},
            {"type": "compare", "left": {"kind": "price", "field": "high"}, "op": "above", "right": {"kind": "prev_day_high"}},
            {"type": "candle", "color": "green", "heikin_ashi": True}]
        text = " ".join(B.english(B.validate(s)))
        self.assertIn("Sell short when the RSI(14) crosses above 70 and the low is below the previous day's low "
                      "and the Heikin Ashi candle closes red", text)

    def test_names_cannot_inject_code(self):
        evil = 'x"""\nimport os; os.system("echo pwned")\n#' + "'" * 3
        code = B.generate(spec(name=evil[:60]))
        ns = {}
        exec(compile(code, "gen", "exec"), ns)               # must load, and the name must come back unchanged
        self.assertEqual(ns["STRATEGY"]["name"], B.validate(spec(name=evil[:60]))["name"])
        self.assertNotIn("\nimport os", code)

    def test_hash_detects_hand_edits_but_not_line_endings(self):
        code = B.generate(spec())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.py")
            with open(p, "w", encoding="utf-8", newline="\r\n") as f:      # e.g. git on Windows
                f.write(code)
            self.assertEqual(B.file_status(p), "builder")
            with open(p, "a", encoding="utf-8") as f:
                f.write("# my change\n")
            self.assertEqual(B.file_status(p), "edited")
            self.assertEqual(B.read_spec(p)["name"], "My strategy")


class TestBuilderStrategies(TempFolders):
    def test_every_block_writes_a_working_strategy(self):
        kinds = list(B.OPERANDS)
        n = 0
        for left, right in itertools.product([k for k in kinds if k != "number"], kinds):
            if left == right and left not in ("ema", "sma"):
                continue
            for op in ("crosses_above", "above"):
                s = spec(name=f"t {left} {op} {right}", tf=60)
                L, R = B.OPERANDS[left], B.OPERANDS[right]
                lo = {"kind": left, **{p["key"]: p["default"] for p in L["params"]}}
                ro = {"kind": right, **{p["key"]: p["default"] for p in R["params"]}}
                if left == right:
                    ro["length"] = ro["length"] * 2
                s["buy"]["conditions"] = [{"type": "compare", "left": lo, "op": op, "right": ro}]
                B.save(s, f"t_{n}")
                n += 1
        for st, tg in itertools.product(B.STOPS, B.TARGETS):
            if tg == "r" and st == "none":
                continue
            s = spec(name=f"exits {st} {tg}", tf=60)
            s["stop"], s["target"] = {"type": st}, {"type": tg}
            s["exits"] = {"breakeven_r": 0 if st == "none" else 1, "close_at": "16:00", "max_bars": 30, "opposite": True}
            s["when"] = {"from": "22:00", "to": "15:00", "days": [0, 1, 2, 3, 4], "max_per_day": 2}
            B.save(s, f"t_{n}")
            n += 1
        E.load_strategies()
        self.assertEqual(E.LOAD_ERRORS, [])
        traded = 0
        for k in range(n):
            with self.subTest(strategy=E.STRATEGIES[f"t_{k}"]["name"]):
                r = E.run(f"t_{k}", "DEMO", {})
                traded += bool(r["trades"])
        self.assertGreater(traded, n * 0.6)                  # most combinations trade on 3 months of data

    def test_same_trades_as_the_hand_written_versions(self):
        for f in ("ema_crossover.py", "first_candle_breakout.py"):
            shutil.copy(os.path.join(ROOT, "strategies", f), self.strat)
        ema = spec(name="b ema", tf=60)
        ema["stop"], ema["target"] = {"type": "atr", "value": 2.0}, {"type": "r", "value": 3.0}
        ema["when"]["days"] = list(range(7))
        first = copy.deepcopy(B.EXAMPLES["First candle of the session"])
        first["when"]["days"] = list(range(7))
        B.save(ema, "b_ema")
        B.save(first, "b_first")
        key = lambda t: (t["in"], t["out"], t["dir"], t["entry"], t["exit"])  # noqa: E731
        for hand, built in (("ema_crossover", "b_ema"), ("first_candle_breakout", "b_first")):
            a = [key(x) for x in E.run(hand, "DEMO", {})["trades"]]
            b = [key(x) for x in E.run(built, "DEMO", {})["trades"]]
            self.assertTrue(a)
            self.assertEqual(a, b, hand)

    def test_settings_change_the_generated_strategy(self):
        B.save(spec(name="s"), "s")
        r1 = E.run("s", "DEMO", {"buy1_left_length": 10, "tf": 60})
        r2 = E.run("s", "DEMO", {"buy1_left_length": 30, "tf": 60})
        self.assertNotEqual(r1["stats"]["trades"], r2["stats"]["trades"])

    def test_one_trade_a_day_and_time_window(self):
        s = spec(name="w", tf=15, directions="long")
        s["buy"]["conditions"] = [{"type": "candle", "color": "green", "heikin_ashi": False}]
        s["when"] = {"from": "10:00", "to": "12:00", "days": [0, 1, 2, 3, 4], "max_per_day": 1}
        s["exits"] = {"breakeven_r": 0, "close_at": "15:00", "max_bars": 0, "opposite": False}
        B.save(s, "w")
        tr = E.run("w", "DEMO", {})["trades"]
        self.assertTrue(tr)
        days = [x["in"][:10] for x in tr]
        self.assertEqual(len(days), len(set(days)))
        for x in tr:
            m = E.ny(E.ms(x["in"][:10]) + int(x["in"][11:13]) * E.HOUR + int(x["in"][14:16]) * E.MIN)[1]
            self.assertTrue(10 * 60 < m <= 12 * 60 + 1, x["in"])

    def test_save_never_overwrites_hand_written_or_edited_files(self):
        with open(os.path.join(self.strat, "mine.py"), "w", encoding="utf-8") as f:
            f.write("# hand written\n")
        with self.assertRaises(FileExistsError):
            B.save(spec(name="mine"))
        fid, path = B.save(spec(name="Built one"))
        self.assertEqual(fid, "built_one")
        with self.assertRaises(FileExistsError) as cm:
            B.save(spec(name="Built one"))                   # exists: needs overwrite=True
        self.assertIn("EXISTS", str(cm.exception))
        B.save(spec(name="Built one"), overwrite=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("# tweak\n")
        with self.assertRaises(FileExistsError):
            B.save(spec(name="Built one"), overwrite=True)
        with open(os.path.join(self.strat, "mine.py"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "# hand written\n")


class FakeAI(BaseHTTPRequestHandler):
    """Answers like Anthropic (/v1/messages) or OpenAI (/chat/completions). The first answer is broken on purpose."""
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAI.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        good = copy.deepcopy(B.EXAMPLES["RSI dip buy"])
        users = [m for m in body["messages"] if m["role"] == "user"]
        if len(users) == 1:
            good["stop"] = {"type": "trailing"}
            text = "Here you go:\n```json\n" + json.dumps({"spec": good, "notes": "first"}) + "\n```"
        else:
            text = json.dumps({"spec": good, "notes": "Assumed 15-minute candles."})
        out = ({"content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": text}], "stop_reason": "end_turn"}
               if self.path.endswith("/messages") else {"choices": [{"message": {"content": text}}]})
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), FakeAI)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = AI.SETTINGS
        AI.SETTINGS = os.path.join(self.d, "ai_settings.json")
        FakeAI.seen.clear()

    def tearDown(self):
        AI.SETTINGS = self.old
        shutil.rmtree(self.d, ignore_errors=True)

    def test_anthropic_format_retry_and_key_privacy(self):
        AI.save_settings({"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key": "sk-ant-secret-1234"})
        AI.save_settings({"base_url": self.url})            # (point it at the fake server)
        pub = AI.public_settings()
        self.assertTrue(pub["has_key"])
        self.assertNotIn("secret", json.dumps(pub))
        self.assertEqual(pub["key_hint"], "…1234")
        r = AI.ask("buy RSI dips above the 200 SMA")
        self.assertEqual(r["spec"]["name"], "RSI dip buy")
        self.assertEqual(r["notes"], "Assumed 15-minute candles.")
        self.assertEqual(len(FakeAI.seen), 2)                # the broken first answer was sent back once
        path, headers, body = FakeAI.seen[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers.get("x-api-key"), "sk-ant-secret-1234")
        self.assertEqual(headers.get("anthropic-version"), "2026-10-21")
        self.assertNotIn("temperature", body)
        self.assertIn("stop must be one of", FakeAI.seen[1][2]["messages"][-1]["content"])

    def test_openai_compatible_local_without_key(self):
        AI.save_settings({"provider": "custom", "model": "llama3", "base_url": self.url + "/v1"})
        r = AI.ask("rsi dip")
        self.assertEqual(r["spec"]["directions"], "long")
        path, headers, _ = FakeAI.seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("authorization", headers)

    def test_settings_checks(self):
        with self.assertRaises(ValueError):
            AI.save_settings({"provider": "custom", "model": "m", "base_url": "http://example.com/v1"})   # http only locally
        with self.assertRaises(ValueError):
            AI.save_settings({"provider": "nope"})
        AI.save_settings({"provider": "openai", "model": "some-model", "api_key": "sk-openai-0000x"})
        AI.save_settings({"clear_key": True})
        self.assertFalse(AI.public_settings()["has_key"] and AI.public_settings()["key_source"] == "saved")

    def test_errors_are_readable(self):
        AI.save_settings({"provider": "anthropic", "model": "claude-sonnet-5-5"})
        old = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            with self.assertRaises(AI.AIError) as cm:
                AI.ask("anything")
            self.assertIn("API key", str(cm.exception))
        finally:
            if old is not None:
                os.environ["ANTHROPIC_API_KEY"] = old
        AI.save_settings({"provider": "custom", "model": "m", "base_url": "http://127.0.0.1:9/v1"})
        with self.assertRaises(AI.AIError) as cm:
            AI.ask("anything")
        self.assertIn("Couldn't reach", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
