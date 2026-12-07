import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Offline tests for the tax records (K-fiscal): every fill goes to fills.csv once
(buys, stop loss buys and sells, with fee and maker/taker), the sync carries fills.csv
to data/ once per trade_id, and equity_v2.csv has a header while
equity.csv is left as it is. No network. Run: python tests/test_fiscal_records.py"""

import ast
import csv
import datetime as dt
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402

# ---------------------------------------------------------------- one row per fill, old and new names
old = kb.fill_record({"trade_id": "t1", "order_id": "o1", "ticker": "KXHIGHNY-1", "side": "no",
                      "action": "buy", "count": 3, "yes_price": 7, "no_price": 93, "fee_cost": 0,
                      "is_taker": False, "created_time": "2026-12-06T10:00:00Z"})
assert old["trade_id"] == "t1" and old["order_id"] == "o1" and old["ticker"] == "KXHIGHNY-1"
assert old["side"] == "no" and old["action"] == "buy" and old["count"] == 3.0
assert old["yes_price_c"] == 7 and old["no_price_c"] == 93 and old["fee_c"] == 0
assert old["is_taker"] is False, old

new = kb.fill_record({"fill_id": "t2", "order_id": "o2", "market_ticker": "KXHIGHNY-2",
                      "outcome_side": "NO", "action": "sell", "count_fp": "2.00",
                      "yes_price_dollars": "0.4000", "no_price_dollars": "0.6000",
                      "fee_cost": "0.0350", "is_taker": True, "created_time": "2026-12-06T11:00:00Z"})
assert new["trade_id"] == "t2" and new["ticker"] == "KXHIGHNY-2"
assert new["side"] == "no" and new["action"] == "sell" and new["count"] == 2.0
assert new["yes_price_c"] == 40 and new["no_price_c"] == 60
assert new["fee_c"] == 3.5, new                       # fractions of a cent are kept
assert new["is_taker"] is True

blank = kb.fill_record({"trade_id": "t3"})              # missing fields stay empty, never invented
assert blank["fee_c"] == "" and blank["is_taker"] == "" and blank["yes_price_c"] == ""
assert set(old) == set(kb.ALL_FILL_FIELDS)

# ---------------------------------------------------------------- track_fills: every fill once
now = dt.datetime.now(dt.timezone.utc)
two_h_ago = (now - dt.timedelta(hours=2)).isoformat()


class FillK:
    def paged(self, path, key, params):
        assert path == "/portfolio/fills"
        return iter([
            {"trade_id": "a1", "order_id": "oa", "ticker": "KXHIGHNY-1", "side": "no", "action": "buy",
             "count": 5, "no_price": 92, "yes_price": 8, "fee_cost": 0, "is_taker": False,
             "created_time": two_h_ago},                                          # entry (maker)
            {"trade_id": "a2", "order_id": "ob", "ticker": "KXHIGHNY-1", "side": "yes", "action": "buy",
             "count": 5, "yes_price": 30, "no_price": 70, "fee_cost": "0.0700", "is_taker": True,
             "created_time": two_h_ago},                                          # stop loss (taker)
            {"trade_id": "a3", "order_id": "oc", "ticker": "KXHIGHNY-2", "side": "no", "action": "sell",
             "count": 2, "no_price": 97, "yes_price": 3, "fee_cost": 0, "is_taker": False,
             "created_time": two_h_ago},                                          # a sale
        ])

    def req(self, method, path, params=None, body=None):
        return {"market": {"yes_bid": 5, "yes_ask": 7}}


for f in (kb.ALL_FILL_FILE, kb.PICK_FILE):
    if os.path.exists(f):
        os.remove(f)
st = {}
kb.track_fills(FillK(), st)
rows = list(csv.DictReader(open(kb.ALL_FILL_FILE)))
assert [r["trade_id"] for r in rows] == ["a1", "a2", "a3"], rows
assert rows[1]["action"] == "buy" and rows[1]["side"] == "yes" and rows[1]["fee_c"] == "7"
assert rows[1]["is_taker"] == "True" and rows[0]["is_taker"] == "False"
assert rows[2]["action"] == "sell"
picks = list(csv.DictReader(open(kb.PICK_FILE)))
assert len(picks) == 1 and picks[0]["ticker"] == "KXHIGHNY-1"   # picks.csv unchanged: NO buys only
kb.track_fills(FillK(), st)                                       # the same fills again: nothing added
assert len(list(csv.DictReader(open(kb.ALL_FILL_FILE)))) == 3
st["all_fills_done"] = [str(i) for i in range(5000)]              # the memory of seen fills stays bounded
kb.track_fills(FillK(), st)
assert len(st["all_fills_done"]) == 300

# ---------------------------------------------------------------- one-time backfill of older fills (S-OPT-K2)
old = lambda i: {"trade_id": f"old{i}", "order_id": f"o{i}", "ticker": "KXHIGHNY-0", "side": "no", "action": "sell",
                 "count": 6, "no_price": 94, "yes_price": 6, "fee_cost": 0, "is_taker": False,
                 "created_time": "2026-12-01T10:00:00Z"}


class BackK:
    """Kalshi fills history in pages of 2; fail=n raises on the nth request (once)."""
    def __init__(self, pages=4, fail=None):
        self.pages, self.fail, self.calls = pages, fail, []

    def req(self, method, path, params=None, body=None):
        assert method == "GET" and path == "/portfolio/fills" and params["min_ts"] == kb.FILLS_BACKFILL_FROM
        self.calls.append(params.get("cursor"))
        if self.fail == len(self.calls):
            self.fail = None
            raise TimeoutError("slow API")
        i = int(params.get("cursor") or 0)
        nxt = str(i + 1) if i + 1 < self.pages else ""
        return {"fills": [old(2 * i), old(2 * i + 1)], "cursor": nxt}


def backfilled():
    return [r["trade_id"] for r in csv.DictReader(open(kb.ALL_FILL_FILE)) if r["trade_id"].startswith("old")]


for f in (kb.ALL_FILL_FILE, kb.PICK_FILE, kb.LOG_FILE):
    if os.path.exists(f):
        os.remove(f)
_pages = kb.FILLS_BACKFILL_PAGES
kb.FILLS_BACKFILL_PAGES = 3                                        # cap per scan
st = {"fills_ts": 123, "fills_pending": {"x": {"t": "T", "paid": 90, "when": two_h_ago}}}
before = {k_: (dict(v) if isinstance(v, dict) else v) for k_, v in st.items()}
bk = BackK(pages=4)
assert kb.backfill_all_fills(bk, st) == 6 and len(bk.calls) == 3   # 3 pages, then stops for this scan
assert not st.get("all_fills_backfilled") and st["fills_backfill_cursor"] == "3"
assert kb.backfill_all_fills(bk, st) == 2 and st["all_fills_backfilled"] and "fills_backfill_cursor" not in st
assert backfilled() == [f"old{i}" for i in range(8)]
assert kb.backfill_all_fills(bk, st) == 0 and len(bk.calls) == 4    # done: never again
assert st["fills_ts"] == before["fills_ts"] and st["fills_pending"] == before["fills_pending"]
assert not os.path.exists(kb.PICK_FILE)                              # picks.csv untouched

# a failure halfway: rows already read are kept, the cursor resumes, the error is logged once per window
os.remove(kb.ALL_FILL_FILE)
st = {}
bk = BackK(pages=4, fail=2)
assert kb.backfill_all_fills(bk, st, now_s=1000) == 2 and st["fills_backfill_cursor"] == "1"
assert not st.get("all_fills_backfilled")
errs = lambda: [r for r in csv.DictReader(open(kb.LOG_FILE)) if r["action"] == "fills_backfill_error"]
assert len(errs()) == 1 and "slow API" in errs()[0]["note"]
bk.fail = 1 + len(bk.calls)                                          # fails again at once, 10 min later
assert kb.backfill_all_fills(bk, st, now_s=1600) == 0 and len(errs()) == 1   # not logged again yet
while not st.get("all_fills_backfilled"):
    kb.backfill_all_fills(bk, st, now_s=5000)
assert backfilled() == [f"old{i}" for i in range(8)]                # resumed: every page once, in order
kb.FILLS_BACKFILL_PAGES = _pages

# track_fills writes today's fills first, then the backfill; a broken backfill never breaks track_fills
os.remove(kb.ALL_FILL_FILE)


class BothK(FillK):
    def req(self, method, path, params=None, body=None):
        if path == "/portfolio/fills":
            raise ConnectionError("down")
        return FillK.req(self, method, path, params, body)


st = {}
kb.track_fills(BothK(), st)
assert [r["trade_id"] for r in csv.DictReader(open(kb.ALL_FILL_FILE))] == ["a1", "a2", "a3"]
assert not st.get("all_fills_backfilled") and st.get("fills_backfill_err_ts")
src = open(os.path.join(ROOT, "engine.py")).read()
tf = src[src.index("def track_fills("):]
tf = tf[:tf.index("\ndef ")]
assert tf.rstrip().endswith("return len(rows)") and tf.index("append_rows(ALL_FILL_FILE") < tf.index("backfill_all_fills(k, st)")

# ---------------------------------------------------------------- settlements: 14 days, extended after a gap (unchanged)
assert kb.SETTLE_LOOKBACK_DAYS == 14 and kb.SETTLE_MAX_DAYS == 90
assert kb.settle_days({"settled_through": time.time() - 200 * 86400}) == 90

# ---------------------------------------------------------------- a non whole number is never truncated
assert kb.fill_record({"trade_id": "t4", "fee_cost": 1.5})["fee_c"] == 1.5
assert kb.fill_record({"trade_id": "t5", "yes_price": 7.0})["yes_price_c"] == 7

# ---------------------------------------------------------------- the sync carries fills.csv to data/
server_src = open(os.path.join(ROOT, "server.py")).read()
assert 'kb.ALL_FILL_FILE = os.path.join(TMP, "fills.csv")' in server_src
assert server_src.count("kb.ALL_FILL_FILE") >= 3                  # set, sent, cleared after ack
assert '"all_fill_rows": extra["all_fill_rows"]' in server_src
rr_src = open(os.path.join(ROOT, "remote_run.py")).read()
assert 'key_fields=["trade_id"]' in rr_src

# ---------------------------------------------------------------- equity_v2.csv: header, no repeats; equity.csv untouched
os.environ.setdefault("RUN_TOKEN", "test-only"); os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:9")
import remote_run as rr  # noqa: E402
d = tempfile.mkdtemp()
# the same trade resent in another format (fee with decimals, is_taker filled in) is one row
fpath = os.path.join(d, "fills.csv")
a = dict(kb.fill_record({"trade_id": "z1", "side": "no", "action": "buy", "count": 1, "no_price": 92}))
b = dict(a, fee_c=0.0, is_taker=False)
rr.append_new(fpath, kb.ALL_FILL_FIELDS, [a], key_fields=["trade_id"])
rr.append_new(fpath, kb.ALL_FILL_FIELDS, [b, dict(a, trade_id="z2")], key_fields=["trade_id"])
assert [r["trade_id"] for r in csv.DictReader(open(fpath))] == ["z1", "z2"]
rr.EQUITY_V2 = os.path.join(d, "equity_v2.csv")
r1 = ["2026-12-07T02:56:11+00:00,194.74,132.88", "2026-12-07T02:59:22+00:00,194.66,132.88"]
rr.write_equity_v2(r1)
rr.write_equity_v2(r1 + ["2026-12-07T03:02:30+00:00,194.70,132.88"])   # a resent batch
lines = open(rr.EQUITY_V2).read().splitlines()
assert lines[0] == "time,equity_usd,cash_usd" and lines.count(lines[0]) == 1
assert lines[1:] == r1 + ["2026-12-07T03:02:30+00:00,194.70,132.88"], lines
rr.write_equity_v2([])
assert len(open(rr.EQUITY_V2).read().splitlines()) == 4
main_src = ast.unparse(next(n for n in ast.parse(rr_src).body
                            if isinstance(n, ast.FunctionDef) and n.name == "main"))
assert "write_equity_v2(out['equity_rows'])" in main_src
assert "EQUITY_V2" not in open(os.path.join(ROOT, "engine.py")).read()   # the engine still writes equity.csv as before

print("All fiscal record checks passed.")
