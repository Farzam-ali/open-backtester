#!/usr/bin/env python3
"""Open Backtester - local web server (standard library only).

    python start.py                 (or double-click start.command on macOS / start.bat on Windows)

Only reachable from this computer (127.0.0.1). Reads the price files in data/ and the strategies in strategies/.
"""
import argparse
import json
import os
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

import urllib.parse

from . import __version__
from . import ai as AI
from . import builder as B
from . import engine as E

APP = "open-backtester"
PORT = int(os.environ.get("OB_PORT", "8777"))
VERSION = __version__          # the page checks this, so an old server still running is noticed
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "web", "index.html")
ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
run_lock = threading.Semaphore(2)
RUNS_DIR = os.path.join(E.ROOT, "saved_runs")        # saved runs live here, on this computer (not in the browser)
recent = {}                                           # run_id -> (request, result) of the last runs, for "Save run"
recent_lock = threading.Lock()


def new_id():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(3).hex()


def safe_id(x):
    x = str(x or "")
    if not x or len(x) > 40 or any(ch not in "0123456789abcdef-" for ch in x):
        raise ValueError("bad run id")
    return x


def run_summary(req, res, name, rid):
    st = res.get("stats") or {}
    tr = res.get("trades") or []
    strat = E.STRATEGIES.get(req.get("strategy"), {}).get("name", req.get("strategy"))
    pr = (res.get("prop") or {}).get("summary") or {}
    return {"id": rid, "name": name, "saved_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "strategy": strat,
            "strategy_id": req.get("strategy"), "market": req.get("market"),
            "period": f"{tr[0]['in'][:10]} → {tr[-1]['out'][:10]}" if tr else "-",
            "total_return_pct": st.get("total_return_pct"), "cagr_pct": st.get("cagr_pct"), "max_dd_pct": st.get("max_dd_pct"),
            "trades": st.get("trades"), "win_rate": st.get("win_rate"), "profit_factor": st.get("profit_factor"),
            "luck_p": st.get("luck_p"), "prop_pass": pr.get("pass_rate") if res.get("prop") else None,
            "settings": " · ".join(f"{k}={v}" for k, v in (res.get("params") or {}).items())}


def list_runs():
    out = []
    if os.path.isdir(RUNS_DIR):
        for f in os.listdir(RUNS_DIR):
            if f.endswith(".meta.json"):
                try:
                    with open(os.path.join(RUNS_DIR, f), encoding="utf-8") as fh:
                        out.append(json.load(fh))
                except (OSError, ValueError):
                    continue
    return sorted(out, key=lambda x: x.get("id", ""), reverse=True)


def save_run(body):
    rid = safe_id(body.get("run_id"))
    with recent_lock:
        got = recent.get(rid)
    if not got:
        raise ValueError("That run is no longer in memory (the backtester restarted). Run it again, then save.")
    req, res = got
    name = str(body.get("name") or "").strip()[:80] or f"{req.get('strategy')} {req.get('market')}"
    os.makedirs(RUNS_DIR, exist_ok=True)
    meta_ = run_summary(req, res, name, rid)
    for path, obj in ((os.path.join(RUNS_DIR, rid + ".json"), {"meta": meta_, "request": req, "result": res}),
                      (os.path.join(RUNS_DIR, rid + ".meta.json"), meta_)):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, default=lambda o: None)
        os.replace(tmp, path)
    return {"ok": True, "saved": meta_, "folder": RUNS_DIR}


def load_run(body):
    rid = safe_id(body.get("id"))
    path = os.path.join(RUNS_DIR, rid + ".json")
    if not os.path.exists(path):
        raise ValueError("saved run not found")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def delete_run(body):
    rid = safe_id(body.get("id"))
    for f in (rid + ".json", rid + ".meta.json"):
        p = os.path.join(RUNS_DIR, f)
        if os.path.exists(p):
            os.remove(p)
    return {"ok": True}


RANGE_CACHE = os.path.join(E.HIST, "_ranges_cache.json")
ranges, ranges_lock = {}, threading.Lock()


def describe(sym):
    """Label for the market list: data/markets.json "description", else guessed from the file name prefix."""
    xi = E.market_info().get(sym) or {}
    if sym == "DEMO" and not xi:
        return "Synthetic random walk - for trying the app, not a real market"
    if xi.get("description"):
        return str(xi["description"])
    if xi.get("exchange"):
        return str(xi["exchange"])
    for pre, what in (("DK_", "Dukascopy, bid/ask"), ("BINANCESPOT_", "Binance spot"), ("BINANCE_", "Binance perpetual"),
                      ("BYBITSPOT_", "Bybit spot"), ("BYBIT_", "Bybit perpetual")):
        if sym.startswith(pre):
            return what
    return ""


def scan_ranges():
    """First and last date of each price file (cached by file size + time, so only new files are read)."""
    try:
        with open(RANGE_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    for f in sorted(os.listdir(E.HIST)) if os.path.isdir(E.HIST) else []:
        mt = E.DATA_RE.match(f)
        if not mt:
            continue
        path = os.path.join(E.HIST, f)
        st = os.stat(path)
        key = "%s|%d|%d" % (f, st.st_size, int(st.st_mtime))
        if key not in cache:
            try:
                first = last = None
                with E._open_text(path) as fh:
                    for line in fh:
                        if not line[:1].isdigit():
                            continue
                        if first is None:
                            first = line
                        last = line
                if first:
                    d = lambda ln: time.strftime("%Y-%m-%d", time.gmtime(E._parse_time(ln.split(",", 1)[0].strip('"')) / 1000))  # noqa: E731
                    cache = {k: v for k, v in cache.items() if not k.startswith(f + "|")}
                    cache[key] = [d(first), d(last)]
            except (OSError, ValueError, EOFError, IndexError):
                continue
        if key in cache:
            sym, res = mt.group(1), mt.group(2)
            with ranges_lock:
                ranges.setdefault(sym, {})[res] = cache[key]
    try:
        with open(RANGE_CACHE + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(RANGE_CACHE + ".tmp", RANGE_CACHE)
    except OSError:
        pass


_scanning = threading.Lock()


def scan_async():
    """Read the dates of new price files in the background (the market list shows them a few seconds later)."""
    if _scanning.acquire(blocking=False):
        def go():
            try:
                scan_ranges()
            finally:
                _scanning.release()
        threading.Thread(target=go, daemon=True).start()


def meta():
    E.load_strategies()
    have = E.available()
    out = []
    for sid, s in E.STRATEGIES.items():
        allm = E.markets_for(sid)
        out.append({"id": sid, "name": s["name"], "about": s["about"], "file": s["file"], "mode": s["mode"], "res": s["res"],
                    "builder": B.file_status(os.path.join(E.STRAT_DIR, s["file"])) if "BUILDER_SPEC" in vars(s["module"]) else None,
                    "markets": [m for m in allm if s["res"] in have.get(m, [])], "all_markets": allm, "params": s["params"]})
    with ranges_lock:
        rg = {k: dict(v) for k, v in ranges.items()}
    if any(r not in rg.get(m, {}) for m, rs in have.items() for r in rs):
        scan_async()
    info = {}
    for m in have:
        same = [x for x in have if x != m and E.base_sym(x) == E.base_sym(m)]
        info[m] = {"desc": describe(m), "ranges": rg.get(m, {}), "longer": same}
    rel = lambda d: os.path.relpath(d, E.ROOT) + os.sep if os.path.normcase(d).startswith(os.path.normcase(E.ROOT)) else d  # noqa: E731
    return {"app": APP, "strategies": out, "data": have, "history_dir": rel(E.HIST), "strategies_dir": rel(E.STRAT_DIR),
            "load_errors": list(E.LOAD_ERRORS), "version": VERSION, "markets": info}


def sweep(body):
    """Run one parameter over a list of values; also split each result into the first and second half of the period."""
    sid, market = body["strategy"], body["market"]
    key, values = body["sweep_key"], body["sweep_values"][:25]
    rows = []
    for v in values:
        params = dict(body.get("params") or {})
        params[key] = v
        r = E.run(sid, market, params, body.get("from") or None, body.get("to") or None, float(body.get("balance") or 10000),
                  news=body.get("news") or None)
        tr = r["trades"]
        half = None
        if tr:
            mid = len(tr) // 2
            a = (tr[mid - 1]["balance"] / float(body.get("balance") or 10000) - 1) * 100 if mid else 0.0
            bb = (tr[-1]["balance"] / tr[mid - 1]["balance"] - 1) * 100 if mid else (tr[-1]["balance"] / float(body.get("balance") or 10000) - 1) * 100
            half = [a, bb]
        s = r["stats"]
        rows.append({"value": v, "trades": s["trades"], "total_return_pct": s["total_return_pct"], "max_dd_pct": s["max_dd_pct"],
                     "win_rate": s["win_rate"], "profit_factor": s["profit_factor"], "luck_p": s["luck_p"], "halves": half})
    return {"key": key, "rows": rows}


class Handler(BaseHTTPRequestHandler):
    server_version = "backtester"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=lambda o: None).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self):
        return self.headers.get("Host", "") in ALLOWED_HOSTS

    def do_GET(self):
        if not self.host_ok():
            return self.reply(403, {"error": "forbidden"})
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/meta":
            return self.reply(200, meta())
        if path == "/api/runs":
            return self.reply(200, {"runs": list_runs(), "folder": RUNS_DIR})
        if path == "/api/builder/catalog":
            return self.reply(200, B.catalog())
        if path == "/api/builder/load":
            sid = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("id") or [""])[0]
            if not E.ID_RE.match(sid):
                return self.reply(400, {"error": "bad strategy id"})
            f = os.path.join(E.STRAT_DIR, sid + ".py")
            try:
                return self.reply(200, {"id": sid, "spec": B.read_spec(f), "status": B.file_status(f)})
            except (OSError, ValueError, SyntaxError) as e:
                return self.reply(400, {"error": str(e)})
        if path == "/api/ai/settings":
            return self.reply(200, AI.public_settings())
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.host_ok():
            return self.reply(403, {"error": "forbidden"})
        origin = self.headers.get("Origin")
        if origin and origin.split("//")[-1] not in ALLOWED_HOSTS:
            return self.reply(403, {"error": "forbidden origin"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 100_000:
                return self.reply(413, {"error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, TypeError):
            return self.reply(400, {"error": "bad request"})
        path = self.path.split("?")[0]
        if path == "/api/quit":                       # a newer copy of the server asks this one to make room
            self.reply(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path.startswith(("/api/builder/", "/api/ai/")):
            return self.builder_post(path, body)
        try:
            with run_lock:
                t0 = time.time()
                if path == "/api/run":
                    res = E.run(body["strategy"], body["market"], body.get("params") or {}, body.get("from") or None,
                                body.get("to") or None, float(body.get("balance") or 10000), prop=body.get("prop") or None,
                                news=body.get("news") or None)
                    res["run_id"] = new_id()
                    with recent_lock:
                        recent[res["run_id"]] = (body, res)
                        for k in sorted(recent)[:-20]:
                            del recent[k]
                elif path == "/api/runs/save":
                    res = save_run(body)
                elif path == "/api/runs/load":
                    res = load_run(body)
                elif path == "/api/runs/delete":
                    res = delete_run(body)
                elif path == "/api/sweep":
                    res = sweep(body)
                else:
                    return self.reply(404, {"error": "not found"})
                res["seconds"] = round(time.time() - t0, 2)
            return self.reply(200, res)
        except E.StrategyError as e:
            return self.reply(400, {"error": "Strategy error - " + str(e), "strategy_error": True})
        except (ValueError, KeyError) as e:
            return self.reply(400, {"error": str(e)})
        except Exception as e:  # show the problem on the page instead of a silent failure
            traceback.print_exc()
            return self.reply(500, {"error": f"{type(e).__name__}: {e}"})


    def builder_post(self, path, body):
        try:
            if path == "/api/builder/preview":
                spec = body.get("spec")
                try:
                    clean = B.validate(spec)
                except B.SpecError as e:
                    return self.reply(200, {"ok": False, "errors": e.errors})
                fid = B.slug(clean["name"])
                f = os.path.join(E.STRAT_DIR, fid + ".py")
                return self.reply(200, {"ok": True, "errors": [], "english": B.english(clean), "code": B.generate(clean),
                                        "file": fid, "exists": B.file_status(f) if os.path.exists(f) else "",
                                        "taken": os.path.exists(f) and B.file_status(f) is None})
            if path == "/api/builder/save":
                try:
                    sid, _ = B.save(body.get("spec"), body.get("file") or None, bool(body.get("overwrite")))
                except B.SpecError as e:
                    return self.reply(400, {"error": "Fix these first: " + "; ".join(e.errors), "errors": e.errors})
                except FileExistsError as e:
                    msg = str(e)
                    return self.reply(409, {"error": msg.replace("EXISTS:", ""), "exists": msg.startswith("EXISTS:")})
                E.load_strategies()
                err = [x["error"] for x in E.LOAD_ERRORS if x["file"] == sid + ".py"]
                if err:                                  # should never happen: the generated file didn't load
                    return self.reply(500, {"error": "The saved strategy didn't load: " + err[0]})
                return self.reply(200, {"id": sid, "file": f"strategies/{sid}.py"})
            if path == "/api/ai/settings":
                return self.reply(200, AI.save_settings(body))
            if path == "/api/ai/ask":
                return self.reply(200, AI.ask(body.get("prompt"), body.get("spec")))
            return self.reply(404, {"error": "not found"})
        except AI.AIError as e:
            return self.reply(502, {"error": str(e)})
        except ValueError as e:
            return self.reply(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.reply(500, {"error": f"{type(e).__name__}: {e}"})


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def replace_old_server():
    """If an older backtester is still running on the port, ask it to stop (it must be this program). True if it did."""
    import urllib.request
    base = f"http://127.0.0.1:{PORT}"
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/api/meta", headers={"Host": f"127.0.0.1:{PORT}"}), timeout=3) as r:
            info = json.loads(r.read())
    except Exception:  # noqa: BLE001
        return False
    old = info.get("version")
    if info.get("app") != APP or old == VERSION:
        return False
    print(f"Another version of Open Backtester ({old}) is running on port {PORT} - replacing it.")
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/api/quit", data=b"{}", method="POST",
                                                      headers={"Content-Type": "application/json"}), timeout=3).read()
    except Exception:  # noqa: BLE001
        return False
    time.sleep(1.5)
    return True


def main(argv=None):
    global PORT, ALLOWED_HOSTS
    ap = argparse.ArgumentParser(description="Open Backtester - local web app")
    ap.add_argument("--port", type=int, default=PORT, help="port (default %(default)s, or set OB_PORT)")
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    a = ap.parse_args(argv)
    PORT = a.port
    ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
    srv = None
    for attempt in range(2):
        try:
            srv = Server(("127.0.0.1", PORT), Handler)
            break
        except OSError:
            if attempt or not replace_old_server():
                print(f"Port {PORT} is busy - Open Backtester is probably already running. Opening it.")
                print(f"(If something else uses that port, start with:  python start.py --port {PORT + 1})")
                if not a.no_browser:
                    webbrowser.open(f"http://localhost:{PORT}")
                return
    E.load_strategies()
    scan_async()                                                      # dates of each price file, for the market list
    print(f"Open Backtester {VERSION} running on http://localhost:{PORT}")
    print(f"  price data:  {E.HIST}")
    print(f"  strategies:  {E.STRAT_DIR}  ({len(E.STRATEGIES)} loaded)")
    for err in E.LOAD_ERRORS:
        print(f"  ! {err['error']}")
    print("Leave this window open while you use it. Press Ctrl+C to stop.")
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
