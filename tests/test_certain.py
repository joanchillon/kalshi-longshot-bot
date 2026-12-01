import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kalshi_bot as kb, edges
from datetime import timedelta
tmp = tempfile.mkdtemp(); kb.CERTAIN_FILE = os.path.join(tmp, "c.csv")
edges.same_day_reading_check = lambda *a: "certain_no"
edges.high_so_far = lambda *a, **k: 71.0
t = "KXHIGHNY-" + kb.now().strftime("%y%b%d").upper() + "-T65"
m = {"ticker": t, "yes_bid": 3, "yes_ask": 5, "volume_24h": 900, "floor_strike": 65,
     "strike_type": "less", "close_time": (kb.now() + timedelta(hours=5)).isoformat()}
st = {}
kb.watch_certain_no(m, st); kb.watch_certain_no(m, st)
rows = open(kb.CERTAIN_FILE).read().strip().splitlines()
assert len(rows) == 2, rows                       # header + one row (deduped per day)
assert ",97," in rows[1] and "71.0" in rows[1], rows[1]
edges.same_day_reading_check = lambda *a: None
kb.watch_certain_no(dict(m, ticker=t + "X"), st)
assert len(open(kb.CERTAIN_FILE).read().strip().splitlines()) == 2
print("All certain-no checks passed.")
