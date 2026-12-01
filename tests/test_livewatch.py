"""Live guard: pulls a watched order when YES rises GUARD_MOVE_C, ignores others."""
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kalshi_bot as kb  # noqa: E402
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
assert logged[-1][1] == "KXA-1" and "live guard" in logged[-1][-1]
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
