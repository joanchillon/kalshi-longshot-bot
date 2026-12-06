import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""A pause (manual, drawdown, stop rule or tails brake) must not cut the late favorites shadow log:
a paused run_once still scans (reads only) and logs shadow rows, sends no order at all, and stops
scanning once the shadow has ended. Offline.
Run:  python tests/test_shadow_while_paused.py"""
import csv, datetime as dt, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402
_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
_rq.Session.request = lambda self, *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402

kb.DRY_RUN = False
kb.edges.check = lambda m, *a, **k: (True, "ok")
kb.edges.in_news_window = lambda *a, **k: None
kb.opening_mid = lambda *a, **k: None
now = kb.now()


def iso(h):
    return (now + dt.timedelta(hours=h)).isoformat().replace("+00:00", "Z")


MARKETS = [{"ticker": "KXFED-26DEC-T4", "event_ticker": "KXFED-26DEC", "yes_bid": 94, "yes_ask": 96,
            "volume_24h": 1000, "close_time": iso(3), "title": "fed", "status": "active"},
           {"ticker": "KXFED-26DEC-T9", "event_ticker": "KXFED-26DEC", "yes_bid": 2, "yes_ask": 3,
            "volume_24h": 1000, "close_time": iso(30), "title": "fed tail", "status": "active"}]


class Fake:
    def __init__(self):
        self.calls = []

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method != "GET":
            raise AssertionError(f"paused run sent {method} {path}")
        if path == "/portfolio/balance":
            return {"balance": 10000, "portfolio_value": 0}
        if path.startswith("/series/"):
            return {"series": {"category": "Economics", "fee_type": "quadratic"}}
        if path.endswith("/orderbook"):
            return {"orderbook": {"yes": [], "no": []}}
        if path.startswith("/markets/"):
            return {"market": next(m for m in MARKETS if m["ticker"] == path.split("/")[2])}
        return {}

    def paged(self, path, key, params):
        self.calls.append(("GET", path))
        return iter([dict(m) for m in MARKETS] if path == "/markets" else [])


def fresh(state):
    d = tempfile.mkdtemp()
    for name in ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "LOCATION_FLAG", "SETTLE_FILE",
                 "SCANLOG_FILE", "SHADOW_LF_FILE", "PRED_FILE", "BOOK_FILE", "FEATURE_FILE", "ORDERS_FILE",
                 "QUEUE_FILE", "CERTAIN_FILE", "METAR_FILE", "PICK_FILE", "FILL_FILE", "CLV_FILE"):
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d
    kb.save_state(state)
    open(kb.PAUSE_FLAG, "w").write("paused for the test\n")


def shadow_rows():
    return list(csv.DictReader(open(kb.SHADOW_LF_FILE))) if os.path.exists(kb.SHADOW_LF_FILE) else []


# 1. paused, shadow running: the scan happens, the shadow row is written, nothing but GETs
fresh({"peak_equity_c": 10000, "series_cat": {"KXFED": {"c": "Economics"}}, "shadow_lf_started": now.timestamp()})
k = Fake()
kb.run_once(k)
assert os.path.exists(kb.PAUSE_FLAG), "the pause stays"
assert ("GET", "/markets") in k.calls, k.calls
assert [r["ticker"] for r in shadow_rows()] == ["KXFED-26DEC-T4"], shadow_rows()
assert all(m == "GET" for m, _ in k.calls), k.calls

# 2. paused, shadow ended: no market scan at all (no cost once the test is over)
fresh({"peak_equity_c": 10000, "series_cat": {}, "shadow_lf_started": now.timestamp(),
       "shadow_lf_ended": now.timestamp()})
k = Fake()
kb.run_once(k)
assert ("GET", "/markets") not in k.calls and shadow_rows() == [], k.calls

# 3. paused, the scan fails: logged as a warning, the run still ends normally and stays paused
fresh({"peak_equity_c": 10000, "series_cat": {}, "shadow_lf_started": now.timestamp()})
_fc = kb.find_candidates
kb.find_candidates = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("scan broke"))
kb.run_once(Fake())
kb.find_candidates = _fc
assert "shadow scan while paused: scan broke" in open(kb.LOG_FILE).read() and os.path.exists(kb.PAUSE_FLAG)
print("All shadow while paused checks passed.")
