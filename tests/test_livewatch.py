import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Live guard: pulls a watched order when YES rises GUARD_MOVE_C, ignores others."""
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402
import livewatch  # noqa: E402

logged, deleted, sent = [], [], []
kb.log = lambda row: logged.append(row)
kb.DRY_RUN = False


class FakeClient:
    def req(self, method, path, params=None, body=None):
        deleted.append(path)
        return {}


class FakeWS:
    def send(self, raw):
        sent.append(json.loads(raw))


g = livewatch.LiveGuard(lambda: FakeClient(), kb)
g.ws, g.status["connected"] = FakeWS(), True
g.set_watch({"KXA-1": {"placed": 5.0, "orders": ["o1"]}, "KXB-1": {"placed": 8.0, "orders": ["o2"]}})
assert sent[-1]["cmd"] == "subscribe" and sorted(sent[-1]["params"]["market_tickers"]) == ["KXA-1", "KXB-1"]
g._on_message(None, json.dumps({"type": "subscribed", "msg": {"channel": "ticker", "sid": 7}}))
assert g.sid == 7
# small move: keep
g._on_message(None, json.dumps({"type": "ticker", "msg": {"market_ticker": "KXA-1",
                                "yes_bid_dollars": "0.05", "yes_ask_dollars": "0.06"}}))
assert not deleted
# YES up 2c+: pull
g._on_message(None, json.dumps({"type": "ticker", "msg": {"market_ticker": "KXA-1",
                                "yes_bid_dollars": "0.07", "yes_ask_dollars": "0.08"}}))
assert deleted == ["/portfolio/events/orders/o1"] and "KXA-1" not in g.watch
q = g.drain_logs()                      # queued for the server to write under its lock
assert q[-1][1] == "KXA-1" and "live guard" in q[-1][-1] and not g.drain_logs()
# watch shrinks: unsubscribe the gone market
g.set_watch({"KXB-1": {"placed": 8.0, "orders": ["o2"]}, "KXC-1": {"placed": 3.0, "orders": ["o3"]}})
cmds = [(m["cmd"], m["params"].get("action"), tuple(m["params"]["market_tickers"])) for m in sent[1:]]
assert ("update_subscription", "add_markets", ("KXC-1",)) in cmds
assert ("update_subscription", "delete_markets", ("KXA-1",)) in cmds
# unwatched market: ignored
g._on_message(None, json.dumps({"type": "ticker", "msg": {"market_ticker": "KXZ-1",
                                "yes_bid_dollars": "0.50", "yes_ask_dollars": "0.60"}}))
assert len(deleted) == 1
print("All live guard checks passed.")

# --- make_room: cancel weaker unfilled orders when cash is short for a better pick
kb.log = lambda row: logged.append(row)
deleted.clear()
st = {"order_score": {"KXW-1": 0.002, "KXW-2": 0.01, "KXP-1": 0.05}}
resting = [{"ticker": "KXW-1", "order_id": "a", "remaining_count": 5, "no_price": 96},
           {"ticker": "KXW-2", "order_id": "b", "remaining_count": 5, "no_price": 95},
           {"ticker": "KXP-1", "order_id": "c", "remaining_count": 3, "no_price": 88}]
freed = kb.make_room(FakeClient(), st, resting, {"ticker": "KXE-9", "score": 0.04}, 300)
assert freed == 480 and deleted == ["/portfolio/events/orders/a"], (freed, deleted)   # weakest first, stop when enough
assert [o["ticker"] for o in resting] == ["KXW-2", "KXP-1"]
freed = kb.make_room(FakeClient(), st, resting, {"ticker": "KXE-9", "score": 0.04}, 10_000)
assert "KXP-1" in [o["ticker"] for o in resting]        # never cancels a pick that ranks close to or above it
print("All live guard checks passed.")

# --- feature log for placed picks
import tempfile  # noqa: E402
kb.FEATURE_FILE = os.path.join(tempfile.mkdtemp(), "f.csv")


class TradesClient:
    def req(self, method, path, params=None, body=None):
        return {"trades": [{"taker_outcome_side": "yes", "count_fp": "40.00"},
                           {"taker_outcome_side": "yes", "count_fp": "5.00"},
                           {"taker_outcome_side": "no", "count_fp": "12.00"}]}


kb.record_features(TradesClient(), {"ticker": "KXPOL-1", "series": "KXPOL", "score": 0.01,
                                    "features": {"mtype": "politics", "yes_mid": 10, "book_ratio": 0.5}})
import csv as _csv  # noqa: E402
row = list(_csv.DictReader(open(kb.FEATURE_FILE)))[0]
assert row["yes_taker_1h"] == "45" and row["no_taker_1h"] == "12" and row["biggest_yes_1h"] == "40"
assert row["yes_trades_1h"] == "2" and row["book_ratio"] == "0.5", row
print("All live guard checks passed.")
