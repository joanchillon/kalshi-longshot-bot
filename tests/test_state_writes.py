import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""K18: state.json is written once per normal scan, plus at once where losing it would cost
(a new peak or day, a day stop, every order sent, an order in doubt, new fill or closing line
rows). A killed process (SIGKILL, out of memory: no finally) keeps all of those. The caches
(scanlog, wx_normals) live in cache.json on the server and never in the synced state.
Run: python tests/test_state_writes.py"""
import ast, copy, datetime as dt, json, os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import requests as _rq  # noqa: E402
_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
_rq.Session.request = lambda self, *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
import risk  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402
kb.DRY_RUN = False
kb.time.sleep = lambda s: None
kb.record_features = lambda *a, **k: None
FILES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "CACHE_FILE", "PAUSE_FLAG", "LOCATION_FLAG", "SETTLE_FILE",
         "FILL_FILE", "FEATURE_FILE", "PICK_FILE", "ALL_FILL_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE",
         "ORDERS_FILE", "METAR_FILE", "PRED_FILE", "BOOK_FILE", "QUEUE_FILE")
REAL_MANAGE = kb.manage_existing
REAL_WRITE = kb._write_json
TODAY = kb.now().astimezone(kb.ET).date().isoformat()


class Killed(BaseException):
    """The process dies here: nothing after it runs and nothing more reaches the disk."""


DEAD = {"on": False}
WRITES = []


def write(path, d):
    if DEAD["on"]:
        return                                   # a killed process writes nothing, not even in finally
    if path == kb.STATE_FILE:
        WRITES.append(copy.deepcopy(d))
    REAL_WRITE(path, d)


kb._write_json = write


def cand(t, price=97):
    return {"ticker": t, "event": t, "game": t, "series": t.split("-")[0], "price": price, "net": 0.03,
            "fee_rate": 0.0, "clv": None, "days": 1, "score": 1.0, "title": t, "features": {}, "market": {},
            "mtype": "financial", "ends": kb.now() + dt.timedelta(hours=10), "reason": "ok",
            "yes_mid": 100 - price, "book": None, "shard": 0}


class Fake:
    def __init__(self, uncertain=(), kill_on=(), forbidden=()):
        self.posts, self.uncertain, self.kill_on = [], set(uncertain), set(kill_on)
        self.forbidden = set(forbidden)

    def req(self, method, path, params=None, body=None):
        if method == "POST":
            if body["ticker"] in self.kill_on:
                DEAD["on"] = True
                raise Killed()
            self.posts.append(body["ticker"])
            if body["ticker"] in self.uncertain:
                raise kb.OrderUncertain("503")
            if body["ticker"] in self.forbidden:
                raise kb.OrderForbidden("403")
            return {"order_id": "o" + body["ticker"], "fill_count": 0}
        if path.startswith("/markets/"):
            return {"market": {"yes_bid": 25, "yes_ask": 27}}
        return {}

    def paged(self, path, key, params):
        return iter([])


def world(state, equity=4000):
    d = tempfile.mkdtemp()
    for name in FILES:
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d
    DEAD["on"] = False
    REAL_WRITE(kb.STATE_FILE, state)
    WRITES.clear()
    kb.account_snapshot = lambda k: (equity, equity, [], [])
    kb.manage_existing = lambda k, st, rest, cancel_old=True: rest
    kb.shard_balances = lambda k, cash: {0: cash}
    return d


def run(fake, candidates=(), kill_in_search=False):
    def search(k, st, blocked):
        st.setdefault("scanlog", {})["KXHIGHNY-1"] = [1, "low_volume", 2, 3]   # caches the scan fills in
        st.setdefault("wx_normals", {})["NYC"] = {"12-07": 45}
        if kill_in_search:
            DEAD["on"] = True
            raise Killed()
        return [dict(c) for c in candidates]
    kb.find_candidates = search
    try:
        kb.run_once(fake)
    except Killed:
        pass
    return json.load(open(kb.STATE_FILE))       # what survived on disk


steady = {"peak_equity_c": 4000, "dd_peak_c": 4000, "dd_peak_since": kb.DD_PEAK_SINCE, "series_cat": {},
          "day": TODAY, "day_start_equity_c": 4000, "day_stopped": False}

# 1. a normal scan with nothing new: one write, and the caches go to cache.json, not state.json
world(dict(steady))
disk = run(Fake())
assert len(WRITES) == 1, len(WRITES)
assert "scanlog" not in disk and "wx_normals" not in disk, sorted(disk)
cache = json.load(open(kb.CACHE_FILE))
assert cache["scanlog"]["KXHIGHNY-1"][1] == "low_volume" and cache["wx_normals"]["NYC"] == {"12-07": 45}
st = kb.load_state(with_cache=True)
assert st["wx_normals"] == {"NYC": {"12-07": 45}}
assert "wx_normals" not in kb.load_state()                    # what the sync sends: no caches
print("ok   normal scan: 1 write, caches in cache.json only")

# 2. an old state.json that still has the caches: kept the first time, then moved to cache.json
world(dict(steady, scanlog={"KXOLD-1": [1, "x", 1, 2]}))
disk = run(Fake())
assert "scanlog" not in disk and "KXOLD-1" in json.load(open(kb.CACHE_FILE))["scanlog"]
print("ok   caches inside an old state are moved, not lost")

# 3. a new peak, then the process is killed mid scan: the new peak is on disk
world(dict(steady), equity=4500)
disk = run(Fake(), kill_in_search=True)
assert disk["peak_equity_c"] == 4500 and disk["dd_peak_c"] == 4500, disk
print("ok   killed after a new peak: the peak survives (the 30% pause keeps its base)")

# 4. a new day, then killed: the day's start equity is on disk
world(dict(steady, day="2026-01-01", day_start_equity_c=9999))
disk = run(Fake(), kill_in_search=True)
assert disk["day"] == TODAY and disk["day_start_equity_c"] == 4000, disk
print("ok   killed after a new day: the day start survives (the daily stop keeps its base)")

# 5. a day stop, then killed: written at once
world(dict(steady, day_start_equity_c=6000), equity=4000)
disk = run(Fake(), kill_in_search=True)
assert disk["day_stopped"] is True, disk
print("ok   day stop written at once")

# 6. an order in doubt, then killed at the next order: the hold is on disk (never resent)
world(dict(steady))
disk = run(Fake(uncertain={"KXAAA-1"}, kill_on={"KXBBB-1"}), [cand("KXAAA-1"), cand("KXBBB-1")])
assert "KXAAA-1" in disk.get("uncertain_orders", {}), disk.get("uncertain_orders")
assert "KXAAA-1" in disk.get("engine_tickers", [])
print("ok   killed after an order in doubt: the 35 min hold survives")

# 6b. a 403, then killed at the next order: the market stays skipped on disk (never retried)
world(dict(steady))
disk = run(Fake(forbidden={"KXAAA-1"}, kill_on={"KXBBB-1"}), [cand("KXAAA-1"), cand("KXBBB-1")])
assert "KXAAA-1" in disk.get("forbidden_orders", {}), disk.get("forbidden_orders")
print("ok   killed after a 403: the market is still skipped")

# 7. an accepted order, then killed at the next one: the order is ours on disk (guard, stop loss)
world(dict(steady))
disk = run(Fake(kill_on={"KXBBB-1"}), [cand("KXAAA-1"), cand("KXBBB-1")])
assert "KXAAA-1" in disk.get("engine_tickers", []) and "KXAAA-1" in disk.get("placed_mid", {}), disk
print("ok   killed after an accepted order: it is still known as ours")

# 8. early exits (pause, location block) still write once, through the finally
for flag in ("PAUSE_FLAG", "LOCATION_FLAG"):
    world(dict(steady))
    open(getattr(kb, flag), "w").write("x")
    run(Fake())
    assert len(WRITES) == 1, (flag, len(WRITES))
print("ok   paused and location blocked scans write once")

# 9. manage_existing: no write when nothing changed; a new fill (picks.csv row) is written at once
kb.manage_existing = REAL_MANAGE
kb.cancel_stale = lambda k, resting: resting
kb.track_orders = lambda *a, **k: None
kb.log_metar = lambda *a, **k: None
world(dict(steady))
st = kb.load_state()
REAL_MANAGE(Fake(), st, [])                     # the first call sets up the fill clock (one write)
WRITES.clear()
REAL_MANAGE(Fake(), st, [])
assert WRITES == [], len(WRITES)                # nothing new: no write
two_h_ago = (kb.now() - dt.timedelta(hours=2)).isoformat()


class FillFake(Fake):
    def paged(self, path, key, params):
        if path == "/portfolio/fills":
            return iter([{"fill_id": "f1", "trade_id": "f1", "ticker": "KXHIGHNY-1", "side": "no",
                          "action": "buy", "no_price": 92, "count": 1, "created_time": two_h_ago}])
        return iter([])


REAL_MANAGE(FillFake(), st, [])
assert len(WRITES) == 1 and "f1" in WRITES[0].get("fills_pending", {}) | {k: 1 for k in WRITES[0].get("fills_done", [])}
print("ok   manage_existing writes only when fill rows were added")

# 10. the code: where the writes are, and the server keeps the caches next to its state
src = open(os.path.join(ROOT, "engine.py")).read()
tree = ast.parse(src)
fn = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
calls = lambda f: [c for c in ast.walk(fn[f]) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "save_state"]
assert len(calls("run_once")) == 1 and "finally" in ast.unparse(fn["run_once"])
assert len(calls("find_candidates")) == 0
assert 'kb.CACHE_FILE = os.path.join(TMP, "cache.json")' in open(os.path.join(ROOT, "server.py")).read()
print("All state write checks passed.")
