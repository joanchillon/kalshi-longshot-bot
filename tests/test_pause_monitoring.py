import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""PAUSED.flag stops new entries only. While paused the engine still reads the account, records
equity, saves Kalshi settlements, tracks fills and cancels stale orders, and a restart (empty
server files) recovers every settlement that happened in the meantime, with no duplicates.
Run:  python tests/test_pause_monitoring.py"""
import csv, datetime as dt, os, sys, tempfile, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402

_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
kb.DD_PEAK_SINCE = ""; kb.rules.WEATHER_TAILS_ONLY = False  # these tests cover the normal rules (all time peak, every type)
from lease_for_tests import grant; grant(kb)  # noqa: E402

FILES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "FILL_FILE", "FEATURE_FILE",
         "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE")


def fresh_dir():
    """A new, empty data folder: what a restarted Render instance starts with."""
    d = tempfile.mkdtemp()
    for name in FILES:
        setattr(kb, name, os.path.join(d, name.lower() + ".csv"))
    kb.DATA_DIR = d
    return d


def iso(days_ago):
    return (kb.now() - dt.timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


class Exchange:
    """Read side of Kalshi plus order calls. Any POST (a new entry) is recorded and fails the test."""
    def __init__(self):
        self.cash, self.value = 9000, 10000
        self.pos = [{"ticker": "KXHIGHMIA-26DEC04-B84.5", "position_fp": "-56.00", "market_exposure_dollars": "19.04"}]
        self.orders = {"old": {"order_id": "old", "ticker": "KXOLD-1", "no_price": 40, "remaining_count": 5,
                               "created_time": iso(3), "status": "resting"}}
        self.settlements = []
        self.calls, self.posts, self.settle_queries = [], [], []

    def settle(self, ticker, days_ago, revenue, cost):
        self.settlements.append({"ticker": ticker, "settled_time": iso(days_ago), "market_result": "no",
                                 "no_count": 10, "yes_count": 0, "revenue": revenue, "no_total_cost": cost,
                                 "yes_total_cost": 0, "fee_cost": 0})

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method == "POST" or method == "PUT":
            self.posts.append(body)
            raise AssertionError(f"new entry while paused: {body}")
        if method == "DELETE":
            self.orders.pop(path.split("/")[-1], None)
            return {}
        if path == "/portfolio/balance":
            return {"balance": self.cash, "portfolio_value": self.value}
        if path.startswith("/portfolio/orders/"):
            return {"order": {"status": "canceled", "fill_count": 0}}
        if path.startswith("/markets/"):
            return {"market": {}, "trades": []}
        return {}

    def paged(self, path, key, params):
        self.calls.append(("GET", path))
        if path == "/portfolio/positions":
            return iter([dict(p) for p in self.pos])
        if path == "/portfolio/orders":
            return iter(list(self.orders.values()))
        if path == "/portfolio/settlements":
            self.settle_queries.append(params.get("min_ts"))
            return iter([s for s in self.settlements
                         if dt.datetime.fromisoformat(s["settled_time"].replace("Z", "+00:00")).timestamp()
                         >= params.get("min_ts", 0)])
        if path in ("/portfolio/fills", "/markets/trades", "/markets"):
            return iter([])
        raise AssertionError(path)


def saved_settlements():
    if not os.path.exists(kb.SETTLE_FILE):
        return []
    return list(csv.DictReader(open(kb.SETTLE_FILE)))


def equity_rows():
    return open(kb.EQUITY_FILE).read().splitlines() if os.path.exists(kb.EQUITY_FILE) else []


kb.DRY_RUN = False
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


# 1. paused: account, equity and settlements still recorded; no entries; stale order cancelled
fresh_dir()
ex = Exchange()
ex.settle("KXRAIN-26DEC04-TPA", 0.1, 1000, 530)
kb.save_state({"peak_equity_c": 28749, "series_cat": {}})
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
check("paused run records an equity reading", len(equity_rows()) == 1 and equity_rows()[0].endswith(",190.00,90.00"),
      equity_rows())
check("paused run saves Kalshi settlements", [r["ticker"] for r in saved_settlements()] == ["KXRAIN-26DEC04-TPA"])
check("paused run reads positions and resting orders",
      ("GET", "/portfolio/positions") in ex.calls and ("GET", "/portfolio/orders") in ex.calls)
check("paused run sends no order (no POST/PUT)", not ex.posts and not any(m in ("POST", "PUT") for m, _ in ex.calls))
check("paused run still cancels a stale resting order", "old" not in ex.orders)
check("pause flag kept", os.path.exists(kb.PAUSE_FLAG))
check("no duplicate PAUSE row while already paused",
      not os.path.exists(kb.LOG_FILE) or "PAUSE," not in open(kb.LOG_FILE).read())

# a second paused run: new settlement added, the old one not repeated
ex.settle("KXHIGHMIA-26DEC04-B84.5", 0.01, 0, 1904)
kb.run_once(ex)
rows = saved_settlements()
check("second paused run adds only the new settlement", [r["ticker"] for r in rows] ==
      ["KXRAIN-26DEC04-TPA", "KXHIGHMIA-26DEC04-B84.5"], [r["ticker"] for r in rows])
check("profit recorded correctly for a loss", rows[1]["profit_c"] == "-1904" and rows[1]["outcome"] == "loss")
check("two equity readings after two paused runs", len(equity_rows()) == 2)
check("peak never lowered while paused", kb.load_state()["peak_equity_c"] == 28749)

# 2. the run that trips the drawdown pause also records settlements and places nothing
fresh_dir()
ex = Exchange()
ex.settle("KXCS2GAME-26DEC041300INNNIC-INN", 0.2, 0, 782)
kb.save_state({"peak_equity_c": 30000, "series_cat": {}})
kb.run_once(ex)
check("drawdown run writes PAUSED.flag", os.path.exists(kb.PAUSE_FLAG))
check("drawdown run logs PAUSE once", open(kb.LOG_FILE).read().count("PAUSE,") == 1)
check("drawdown run saves settlements", len(saved_settlements()) == 1)
check("drawdown run places nothing", not ex.posts)

# 3. not paused: same monitoring path still runs before entries (behaviour unchanged)
fresh_dir()
ex = Exchange()
ex.cash, ex.value = 20000, 10000
ex.settle("KXRAIN-26DEC04-SATX", 0.1, 600, 576)
kb.save_state({"peak_equity_c": 30000, "series_cat": {}, "day": kb.now().astimezone(kb.ET).date().isoformat(),
               "day_start_equity_c": 30000})   # day stop on: reaches the shared path, then stops before entries
kb.run_once(ex)
check("unpaused run uses the same settlement path", len(saved_settlements()) == 1 and not os.path.exists(kb.PAUSE_FLAG))

# 4. restart: a new instance has empty files; the first paused run recovers settlements from the gap
d_before = fresh_dir()
ex = Exchange()
kb.save_state({"peak_equity_c": 28749, "series_cat": {}})
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
saved_state = kb.load_state()                 # what GitHub holds (synced state)
ex.settle("KXHIGHLAX-26DEC04-B65.5", 0.05, 0, 1872)     # settles while the server is down
ex.settle("KXHIGHTBOS-26DEC04-B54.5", 0.04, 0, 1947)
fresh_dir()                                    # restart: TMP wiped
kb.save_state(saved_state)                     # restore_from_github / first sync brings state back
open(kb.PAUSE_FLAG, "w").write("paused (restored from GitHub)")
kb.run_once(ex)
got = sorted(r["ticker"] for r in saved_settlements())
check("restart recovers settlements made during the outage",
      got == ["KXHIGHLAX-26DEC04-B65.5", "KXHIGHTBOS-26DEC04-B54.5"], got)
# the repo copy keeps rows already saved; merging the server's full file adds no duplicates
repo = os.path.join(d_before, "repo_settlements.csv")
kb.merge_settlements(repo, saved_settlements())
kb.merge_settlements(repo, saved_settlements())
check("merging the same rows twice adds no duplicates", len(list(csv.DictReader(open(repo)))) == 2)

# 5. long outage: lookback reaches back past 60 days to the last complete fetch
fresh_dir()
ex = Exchange()
ex.settle("KXOLDGAP-1", 65, 1000, 500)        # settled 65 days ago, after our last fetch
st = {"peak_equity_c": 28749, "series_cat": {}, "settled_through": time.time() - 70 * 86400}
kb.save_state(st)
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
check("after a 70 day gap the 65 day old settlement is recovered",
      [r["ticker"] for r in saved_settlements()] == ["KXOLDGAP-1"])
check("lookback after the gap is about 71 days", kb.settle_days(st) == 71, kb.settle_days(st))
check("lookback is 60 days normally", kb.settle_days({"settled_through": time.time() - 600}) == 60)
check("lookback is capped at 90 days", kb.settle_days({"settled_through": time.time() - 400 * 86400}) == 90)
check("settled_through advances after a good fetch", kb.load_state()["settled_through"] > time.time() - 60)

# 6. a failed settlement fetch does not advance settled_through (the gap is retried next run)
fresh_dir()
ex = Exchange()
before = time.time() - 30 * 86400
kb.save_state({"peak_equity_c": 28749, "series_cat": {}, "settled_through": before})
open(kb.PAUSE_FLAG, "w").write("paused")
orig = ex.paged
ex.paged = lambda p, k, params: (_ for _ in ()).throw(RuntimeError("kalshi down")) if p == "/portfolio/settlements" \
    else orig(p, k, params)
kb.run_once(ex)
check("failed fetch keeps the old settled_through", kb.load_state()["settled_through"] == before)
check("failed fetch still records equity", len(equity_rows()) == 1)

# 7. the server sync hands paused equity rows and settlements to GitHub
import server  # noqa: E402
fresh_dir()
for name in ("LOG_FILE", "EQUITY_FILE", "SETTLE_FILE", "PAUSE_FLAG", "STATE_FILE"):
    setattr(server.kb, name, getattr(kb, name))
server.snapshot = lambda state: {}
server.STATUS["state_restored"] = True
ex = Exchange()
ex.settle("KXRAIN-26DEC04-TPA", 0.1, 1000, 530)
kb.save_state({"peak_equity_c": 28749, "series_cat": {}})
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
out = server.sync({"paused": True, "dry_run": False})
check("sync while paused carries the equity reading", len(out["equity_rows"]) == 1, out["equity_rows"])
check("sync while paused carries settlements", [r["ticker"] for r in out["settlements"]] == ["KXRAIN-26DEC04-TPA"])
check("sync keeps the pause", out["paused"] and os.path.exists(kb.PAUSE_FLAG))

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
