"""Run with:  python -m unittest discover -s tests -v     (standard library only)"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from backtester import engine as E  # noqa: E402
from backtester import server  # noqa: E402

DEMO = os.path.join(ROOT, "data", "DEMO_1m.csv.gz")


class TempFolders(unittest.TestCase):
    """Each test gets its own data and strategies folders (the real ones are untouched)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ob_test_")
        self.data = os.path.join(self.tmp, "data")
        self.strat = os.path.join(self.tmp, "strategies")
        os.makedirs(self.data)
        os.makedirs(self.strat)
        shutil.copy(DEMO, self.data)
        self._old = (E.HIST, E.STRAT_DIR)
        E.HIST, E.STRAT_DIR = self.data, self.strat
        E._cache.clear()
        E._strat_files.clear()
        E._loaded_once = False

    def tearDown(self):
        E.HIST, E.STRAT_DIR = self._old
        E._cache.clear()
        E._strat_files.clear()
        E._loaded_once = False
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        path = os.path.join(self.strat, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        st = os.stat(path)                       # make sure a rewrite within the same second is noticed
        os.utime(path, (st.st_atime, st.st_mtime + len(text) % 97 + 1))
        return path


class TestData(TempFolders):
    def test_demo_loads(self):
        self.assertIn("DEMO", E.available())
        b = E.load("DEMO")
        self.assertGreater(b["n"], 50000)
        self.assertTrue(b["two_sided"])
        self.assertTrue(all(b["ac"][i] >= b["bc"][i] for i in range(0, b["n"], 997)))

    def test_one_price_csv_any_time_format(self):
        rows = ["time,open,high,low,close,volume"]
        for k in range(300):
            mm = k % 60
            hh = 14 + k // 60
            rows.append(f"2024-03-01 {hh:02d}:{mm:02d},{100 + k * 0.01:.2f},{100.2 + k * 0.01:.2f},{99.9 + k * 0.01:.2f},{100.1 + k * 0.01:.2f},5")
        rows.append(rows[5])                                # a duplicate row
        with open(os.path.join(self.data, "MYCSV_1m.csv"), "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        with open(os.path.join(self.data, "markets.json"), "w", encoding="utf-8") as f:
            json.dump({"MYCSV": {"fee_pct": 0.1, "slippage_pct": 0.0}}, f)
        b = E.load("MYCSV")
        self.assertEqual(b["n"], 300)
        self.assertFalse(b["two_sided"])
        self.assertAlmostEqual(b["fee"], 0.001)
        self.assertAlmostEqual(E.entry_price(b, 0, 1), 100.0 * 1.001)
        self.assertEqual(E.iso(b["t"][0]), "2024-03-01 14:00")

    def test_headerless_and_seconds(self):
        with open(os.path.join(self.data, "SECS_1m.csv"), "w", encoding="utf-8") as f:
            for k in range(10):
                f.write(f"{1704067200 + 60 * k},1,2,0.5,1.5\n")
        b = E.load("SECS")
        self.assertEqual(b["n"], 10)
        self.assertEqual(E.iso(b["t"][0]), "2024-01-01 00:00")

    def test_clocks(self):
        t = E.ms("2024-07-01") + 13 * E.HOUR + 30 * E.MIN       # 13:30 UTC in July
        self.assertEqual(E.local(t, "New York")[1], 9 * 60 + 30)
        self.assertEqual(E.local(t, "London")[1], 14 * 60 + 30)
        t = E.ms("2024-01-15") + 14 * E.HOUR + 30 * E.MIN       # 14:30 UTC in January
        self.assertEqual(E.local(t, "New York")[1], 9 * 60 + 30)
        self.assertEqual(E.local(t, "Sydney")[1], (14 + 11) % 24 * 60 + 30)


SIMPLE = '''
from backtester import api as bt
STRATEGY = {"name": "T simple", "params": [bt.p("tf", "tf", 15, options=[5, 15]), bt.p("n", "n", 20, min=2, max=100)]}
def signal(P, c, i):
    if c.position is None and c.close[i] > c.highest(P["n"])[i - 1]:
        return bt.Buy(stop=c.low[i] - c.atr(14)[i], target_r=2, breakeven_r=1)
    if c.position is not None and c.position.bars >= 8:
        return bt.Close(why="time")
'''


class TestStrategies(TempFolders):
    def test_builtin_strategies_load_and_run_on_demo(self):
        E.STRAT_DIR = os.path.join(ROOT, "strategies")
        E.load_strategies()
        self.assertEqual(E.LOAD_ERRORS, [], E.LOAD_ERRORS)
        self.assertGreaterEqual(len(E.STRATEGIES), 5)
        for sid in E.STRATEGIES:
            with self.subTest(strategy=sid):
                r = E.run(sid, "DEMO", {}, prop={"account": 100000})
                self.assertIn("stats", r)
                for x in r["trades"]:
                    self.assertLessEqual(x["in"], x["out"])

    def test_templates_work(self):
        for name in ("_template_simple.py", "_template_full.py"):
            with open(os.path.join(ROOT, "strategies", name), encoding="utf-8") as f:
                self.write("copy" + name, f.read())
        E.load_strategies()
        self.assertEqual(E.LOAD_ERRORS, [])
        for sid in ("copy_template_simple", "copy_template_full"):
            r = E.run(sid, "DEMO", {})
            self.assertGreater(r["stats"]["trades"], 0, sid)

    def test_simple_mode_fills_and_sizing(self):
        self.write("t_simple.py", SIMPLE)
        E.load_strategies()
        S = E.STRATEGIES["t_simple"]
        self.assertEqual(S["mode"], "simple")
        self.assertEqual({p["key"] for p in S["params"]}, {"tf", "n", "risk", "longs", "shorts"})
        r = E.run("t_simple", "DEMO", {"risk": 2})
        tr = r["trades"]
        self.assertGreater(len(tr), 20)
        b = E.load("DEMO")
        for x in tr:
            self.assertEqual(x["dir"], "LONG")
            self.assertAlmostEqual(x["pnl_pct"], 2 * x["R"], delta=0.02)
            self.assertIn(x["why"], ("stop", "target", "breakeven", "time", "end of data"))
        e = r["trades"][0]
        i = E.first_index_at(b, E.ms(e["in"][:10]) + int(e["in"][11:13]) * E.HOUR + int(e["in"][14:16]) * E.MIN)
        self.assertAlmostEqual(e["entry"], round(b["ao"][i], 5))            # bought at the ask of that minute
        self.assertGreater(r["stats"]["exits"].get("target", 0), 0)
        self.assertEqual(E.run("t_simple", "DEMO", {"longs": False})["stats"]["trades"], 0)

    def test_random_data_has_no_big_edge(self):
        self.write("t_simple.py", SIMPLE)
        s = E.run("t_simple", "DEMO", {})["stats"]
        self.assertLess(s["avg_R"], 0.3)

    def test_date_range(self):
        self.write("t_simple.py", SIMPLE)
        r = E.run("t_simple", "DEMO", {}, "2024-02-01", "2024-02-29")
        self.assertTrue(r["trades"])
        self.assertTrue(all("2024-02-01" <= x["in"][:10] <= "2024-02-29" for x in r["trades"]))

    def test_broken_file_is_reported_not_fatal(self):
        self.write("t_simple.py", SIMPLE)
        self.write("t_broken.py", "from backtester import api as bt\nSTRATEGY = {'name': 'x', 'params': []\ndef signal(P, c, i):\n  pass\n")
        self.write("t_nofunc.py", "STRATEGY = {'name': 'y'}\n")
        E.load_strategies()
        self.assertIn("t_simple", E.STRATEGIES)
        files = {e["file"]: e["error"] for e in E.LOAD_ERRORS}
        self.assertIn("t_broken.py", files)
        self.assertIn("line", files["t_broken.py"])
        self.assertIn("t_nofunc.py", files)

    def test_readme_example(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            text = f.read()
        code = text.split("```python\n", 1)[1].split("```", 1)[0]
        self.write("readme_example.py", code)
        E.load_strategies()
        self.assertEqual(E.LOAD_ERRORS, [])
        self.assertGreater(E.run("readme_example", "DEMO", {})["stats"]["trades"], 0)

    def test_runtime_error_points_at_the_file(self):
        self.write("t_err.py", "from backtester import api as bt\nSTRATEGY = {'name': 'e', 'params': []}\n"
                               "def signal(P, c, i):\n    return 1 / 0\n")
        with self.assertRaises(E.StrategyError) as cm:
            E.run("t_err", "DEMO", {})
        self.assertIn("t_err.py line 4", str(cm.exception))

    def test_edit_is_picked_up_without_restart(self):
        self.write("t_simple.py", SIMPLE)
        E.load_strategies()
        self.assertEqual(E.STRATEGIES["t_simple"]["name"], "T simple")
        self.write("t_simple.py", SIMPLE.replace('"T simple"', '"T simple v2"'))
        E.load_strategies()
        self.assertEqual(E.STRATEGIES["t_simple"]["name"], "T simple v2")


class TestServer(TempFolders):
    def test_meta_and_run(self):
        self.write("t_simple.py", SIMPLE)
        srv = server.Server(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        server.ALLOWED_HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            def call(method, path, body=None, host=f"127.0.0.1:{port}"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                c.request(method, path, body=json.dumps(body) if body is not None else None,
                          headers={"Host": host, "Content-Type": "application/json"})
                r = c.getresponse()
                return r.status, r.read()
            st, raw = call("GET", "/api/meta")
            self.assertEqual(st, 200)
            m = json.loads(raw)
            self.assertEqual(m["app"], "open-backtester")
            self.assertEqual([s["id"] for s in m["strategies"]], ["t_simple"])
            self.assertEqual(m["strategies"][0]["markets"], ["DEMO"])
            st, raw = call("POST", "/api/run", {"strategy": "t_simple", "market": "DEMO", "params": {}})
            self.assertEqual(st, 200, raw[:300])
            self.assertGreater(json.loads(raw)["stats"]["trades"], 0)
            st, _ = call("GET", "/", host="evil.example:80")
            self.assertEqual(st, 403)                                    # other sites can't read it
            st, raw = call("GET", "/")
            self.assertEqual(st, 200)
            self.assertIn(b"Open Back", raw)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
