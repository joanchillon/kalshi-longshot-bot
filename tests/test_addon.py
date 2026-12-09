import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine as kb
kb.risk.ENFORCE = False   # calls order paths outside a scan to test something else; the gate itself: test_risk*.py
from lease_for_tests import grant; grant(kb)   # this test engine holds the lease
kb.DRY_RUN = False
kb.LOG_FILE = os.path.join(tempfile.mkdtemp(), "log.csv") if hasattr(kb, "LOG_FILE") else None
logged = []
kb.log = lambda row: logged.append(row)
class K:
    fills = []
    def __init__(self, yb): self.yb, self.orders = yb, []
    def paged(self, path, key, params): return list(self.fills)
    def req(self, m, path, **kw):
        if m == "POST": self.orders.append(kw["body"]); return {"fill_count": "3"}
        return {"market": {"yes_bid_dollars": f"{self.yb/100:.4f}", "yes_ask_dollars": f"{(self.yb+1)/100:.4f}"}}
pos = [{"ticker": "KXHIGHNY-26DEC02-B60.5", "position_fp": "-10", "market_exposure_dollars": "9.60"},
       {"ticker": "KXINXU-26DEC02-T7000", "position_fp": "-10", "market_exposure_dollars": "9.00"}]
st = {"engine_tickers": [p["ticker"] for p in pos]}
k = K(20)
spent = kb.add_on_spikes(k, st, pos, [], 20000, 25000)   # $200 cash, $250 equity
assert len(k.orders) == 1, k.orders                      # weather only
o = k.orders[0]
assert o["side"] == "ask" and o["price"] == "0.2000" and o["time_in_force"] == "immediate_or_cancel"
assert o["count"] == "6.00", o                           # 2% of $250 = $5 at 80c -> 6 contracts
assert spent > 0 and st["added_on"] == ["KXHIGHNY-26DEC02-B60.5"]
kb.add_on_spikes(k, st, pos, [], 20000, 25000)
assert len(k.orders) == 1                                # once per market
k2 = K(10); st2 = {"engine_tickers": [pos[0]["ticker"]]}
kb.add_on_spikes(k2, st2, pos, [], 20000, 25000)
assert not k2.orders                                     # YES below 15c: nothing
k3 = K(30); st3 = {"engine_tickers": [pos[0]["ticker"]]}
kb.add_on_spikes(k3, st3, pos, [{"ticker": pos[0]["ticker"], "remaining_count": 1, "no_price": 70}], 20000, 25000)
assert not k3.orders                                     # resting order there already
print("All add-on checks passed.")

# middle brackets: own slot per event, no add-on on them, edge higher than tails
assert kb.event_tag("KXHIGHNY-26DEC02-B60.5", 45) == "|mid" and kb.event_tag("KXHIGHNY-26DEC02-B60.5", 3) == ""
assert kb.event_tag("KXINXU-26DEC02-T7000", 45) == ""
assert kb.edges.expected_edge("weather", 45) > kb.edges.expected_edge("weather", 3)
mid_pos = [{"ticker": "KXHIGHNY-26DEC02-B62.5", "position_fp": "-10", "market_exposure_dollars": "5.50"}]
k4 = K(60); st4 = {"engine_tickers": [mid_pos[0]["ticker"]]}
kb.add_on_spikes(k4, st4, mid_pos, [], 20000, 25000)
assert not k4.orders                                     # NO bought at 55c: not a tail, no add-on
# after a restart the state may have forgotten an add-on: the fills still show it
k5 = K(25); k5.fills = [{"ticker": pos[0]["ticker"], "side": "no", "action": "buy", "no_price_dollars": "0.7800", "count_fp": "6"}]
st5 = {"engine_tickers": [pos[0]["ticker"]]}
kb.add_on_spikes(k5, st5, pos, [], 20000, 25000)
assert not k5.orders and pos[0]["ticker"] in st5["added_on"]
print("All middle bracket checks passed.")
