"""Cutover check data: the sync reports positions, resting orders and a state digest, and never fails."""
import os, sys, json, tempfile
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server

st = {"peak_equity_c": 20000, "engine_tickers": {"A": 1, "B": 1}, "z": [1, 2]}
assert server.state_digest(st) == server.state_digest(json.loads(json.dumps(st, indent=3)))   # format-proof
assert server.state_digest(st) != server.state_digest(dict(st, peak_equity_c=1))

class K:
    def paged(self, path, key, params):
        if "positions" in path:
            return [{"ticker": "X-1", "position_fp": "5.00"}, {"ticker": "Y-1", "position_fp": "0.00"}]
        return [{"order_id": "o2"}, {"order_id": "o1"}]
server.client = lambda: K()
s = server.snapshot(st)
assert s["positions"] == [["X-1", "5.00"]] and s["resting_orders"] == ["o1", "o2"] and s["engine_tickers"] == 2
assert s["engine_ticker_names"] == ["A", "B"] and s["lease_held"] is False   # no host name here: no lease
st_list = dict(st, engine_tickers=["Z-1", "A-1"])
assert server.snapshot(st_list)["engine_ticker_names"] == ["A-1", "Z-1"]

def boom():
    raise RuntimeError("no key")
server.client = boom
s = server.snapshot(st)
assert "error" in s and s["state_sha256"] == server.state_digest(st)
print("snapshot ok")
