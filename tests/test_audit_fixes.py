"""Checks for the Dec 4 audit fixes: shared order price, restore gate, live log queue,
one failing job not delaying the others, opening price retried for new markets."""
import os, sys, tempfile, time, datetime as dt
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server, engine as kb, backtest

# 1. one order price for live and backtest
assert kb.order_price("KXHIGHNY-26DEC05-B40", 3, 96, 98) == 96          # weather tail joins the bid
assert kb.order_price("KXHIGHNY-26DEC05-B40", 50, 49, 52) == 48         # weather middle rests 1c under
assert kb.order_price("KXNBAGAME-26DEC05DALPHI-PHI", 60, 39, 42) == 40  # others improve the bid by 1c
assert kb.order_price("KXNBAGAME-26DEC05DALPHI-PHI", 60, 39, 40) == 39  # but never cross
src = open(backtest.__file__).read()
assert "kb.order_price(" in src and "min(mids) > 30" not in src

# 2. backtest cache keeps favorites (YES above 30c the whole time)
backtest.store_candles("KXT-1", 0, 10, [{"end_period_ts": 5, "volume": 1,
                        "yes_bid": {"close_dollars": "0.60"}, "yes_ask": {"close_dollars": "0.62"}}])
assert not backtest.CACHE["candles"]["KXT-1"].get("skip")

# 3. no self start on an empty state: wait until GitHub's saved state is reachable
server.STATUS.update(synced=False, started=time.time() - 3600)
server.restore_from_github = lambda: False
server.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    server.loop()
except StopIteration:
    pass
assert not server.STATUS["synced"]

# 4. a crash in one job doesn't delay the next one
ran = []
server.STATUS.update(last_stop_loss=0, last_guard=0)
server.run_job("last_stop_loss", 1, lambda: 1 / 0)
server.run_job("last_guard", 1, lambda: ran.append("guard"))
assert ran == ["guard"] and server.STATUS["last_error"] is None

# 5. live guard log rows are written by the server, not the websocket thread
class G:
    rows = [["cancel", "KXA-1", "", "", "", "", "live guard"]]
    def drain_logs(self):
        r, self.rows = self.rows, []
        return r
logged = []
kb.log, server.LIVE = (lambda row: logged.append(row)), G()
server.flush_live_logs()
assert logged and logged[0][1] == "KXA-1"

# 6. opening price: a brand new market with no candle yet is asked again later
class K:
    def req(self, *a, **k):
        return {"candlesticks": []}
st = {}
m = {"ticker": "KXNEW-1", "open_time": (kb.now() - dt.timedelta(minutes=20)).isoformat()}
assert kb.opening_mid(K(), m, st) is None and "KXNEW-1" not in st.get("open_mid", {})
m["open_time"] = (kb.now() - dt.timedelta(hours=8)).isoformat()
assert kb.opening_mid(K(), m, st) is None and "KXNEW-1" in st["open_mid"]
print("audit fixes ok")
