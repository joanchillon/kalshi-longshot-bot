import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys, tempfile, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine as kb
d = tempfile.mkdtemp()
kb.SCANLOG_FILE, kb.ORDERS_FILE, kb.METAR_FILE = (os.path.join(d, n) for n in ("s.csv", "o.csv", "m.csv"))
st = {}
# scan log: logged once, again only when the decision changes
kb.scan_note(st, "KXHIGHNY-26DEC03-B48.5", 40, 42, 900, 20, "passed")
kb.scan_note(st, "KXHIGHNY-26DEC03-B48.5", 40, 42, 900, 20, "passed")
kb.scan_note(st, "KXHIGHNY-26DEC03-B48.5", 40, 42, 900, 20, "yes_pressure")
kb.scan_note(st, "KXSOMETHING-1", 10, 11, 900, 20, "passed")          # not a type we pick: skipped
assert [r["decision"] for r in kb.scan_note.rows] == ["passed", "yes_pressure"], kb.scan_note.rows
# order outcomes
class K:
    def req(self, m, path, **kw):
        return {"order": {"status": "canceled", "fill_count_fp": "4.00", "last_update_time": "2026-12-02T15:30:00Z"}}
    def paged(self, path, key, params):
        return [{"taker_outcome_side": "yes", "yes_price_dollars": "0.0300", "count_fp": "5", "created_time": "2026-12-02T15:10:00Z"},
                {"taker_outcome_side": "yes", "yes_price_dollars": "0.0500", "count_fp": "2", "created_time": "2026-12-02T15:05:00Z"},
                {"taker_outcome_side": "no", "yes_price_dollars": "0.0300", "count_fp": "9", "created_time": "2026-12-02T15:01:00Z"},
                {"taker_outcome_side": "yes", "yes_price_dollars": "0.0200", "count_fp": "9", "created_time": "2026-12-02T15:01:00Z"}]
st["orders_open"] = {"abc": {"ticker": "KXHIGHNY-26DEC03-T40", "price": 97, "count": 4, "placed": "2026-12-02T15:00:00Z"},
                     "live": {"ticker": "X", "price": 97, "count": 1, "placed": "2026-12-02T15:00:00Z"}}
kb.track_orders(K(), st, [{"order_id": "live"}])
r = list(csv.DictReader(open(kb.ORDERS_FILE)))
assert len(r) == 1 and r[0]["touch_trades"] == "2" and r[0]["through_trades"] == "1" and r[0]["first_touch_min"] == "5.0", r
assert float(r[0]["filled"]) == 4 and "live" in st["orders_open"] and "abc" not in st["orders_open"]
# station readings: new ones only, once an hour
obs = [{"icaoId": "KNYC", "obsTime": 1764688000, "temp": 5.0}, {"icaoId": "KNYC", "obsTime": 1764691600, "temp": 6.1}]
kb.log_metar(st, get=lambda u, p: obs)
kb.log_metar(st, get=lambda u, p: obs)                 # within the hour: nothing
st["metar_logged"] = 0
kb.log_metar(st, get=lambda u, p: obs + [{"icaoId": "KNYC", "obsTime": 1764695200, "temp": 7.2}])
assert len(list(csv.DictReader(open(kb.METAR_FILE)))) == 3
print("All data log checks passed.")
