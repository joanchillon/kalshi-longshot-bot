import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Offline tests: market type rules, fill quality, closing line value. No network.
Run: python tests/test_tracking.py"""

import csv
import datetime as dt
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import edges  # noqa: E402
import engine as kb  # noqa: E402
import rules  # noqa: E402

# ---------------------------------------------------------------- rules per type
cases = {
    ("KXHIGHNY", ""): "weather", ("KXLOWTCHI", ""): "weather",
    ("KXINX", ""): "financial", ("KXUSDJPY", ""): "financial", ("KXFOO", "Financials"): "financial",
    ("KXAAAGASD", ""): "published", ("KXAAAGASW", ""): "published_wk", ("KXTSAW", ""): "published_wk",
    ("KXCPI", ""): "econ_release", ("KXFEDDECISION", ""): "econ_release",
    ("KXJOBLESSCLAIMS", ""): "econ_release", ("KXNEWECON", "Economics"): "econ_release",
    ("KXNFLGAME", "Sports"): "sports", ("KXDFBPOKALADVANCE", "Sports"): "sports",
    ("KXBTCD", ""): "crypto", ("KXWTI", ""): "crypto", ("KXBTC15M", ""): "skip",
    ("KXSOMETHING", "Politics"): "politics", ("KXSOMETHING", "Mentions"): "mentions",
    ("KXOSCARS", "Entertainment"): "culture", ("KXHOUSERACE", "Elections"): "elections",
    ("KXGPT", "Science and Technology"): "tech",
    ("KXREDBULLPOS", "Financials"): "skip", ("KXC4POS", "Financials"): "skip",
    ("KXTESLADELIVERIES", "Companies"): "skip",
}
for (series, cat), want in cases.items():
    got = rules.classify(series, cat)
    assert got == want, (series, cat, got, want)

assert rules.allows("econ_release", 10) == (False, "type_econ_release_skipped")
assert rules.allows("politics", 10, hours_left=24)[0] is False and rules.allows("politics", 10, hours_left=24*10, days_left=10)[0] is True and rules.allows("mentions", 10)[0] is False
assert rules.allows("elections", 10, hours_left=24, days_left=2)[0] is True
assert rules.allows("elections", 5)[1] == "type_elections_price"          # 5c too cheap for elections
assert rules.allows("weather", 4) == (True, "ok")                        # but fine for weather
assert rules.allows("weather", 6)[1] == "type_weather_price_gap"         # weather is 2-4.5c and 30-70c
assert rules.allows("weather", 45, 20, 1)[0] and rules.allows("weather", 75, 20, 1)[0] and not rules.allows("weather", 85)[0]
assert rules.allows("elections", 10, hours_left=1.5)[1] == "type_elections_too_close_to_end"
assert rules.allows("elections", 10, hours_left=7, days_left=8)[1] == "type_elections_too_far_ahead"
for dropped in ("crypto", "published", "published_wk", "tech", "culture"):
    assert rules.allows(dropped, 10)[1] == f"type_{dropped}_skipped"   # lost on real fills
assert rules.allows("other", 10)[1] == "type_other_skipped"     # lost in the backtest
assert rules.allows("elections", 10, hours_left=10, days_left=4)[1] == "type_elections_too_far_ahead"

# edges.check uses the type rules and per type auto blocking
today = dt.datetime.now(dt.timezone.utc).date()
edges.check.poly_search = lambda q: {}
assert edges.check({"ticker": "KXCPI-30DEC-T3", "title": "CPI"}, 10, None, today, {}, set())[1] == \
    "type_econ_release_skipped"
assert edges.check({"ticker": "KXINX-30DEC05-B6000", "title": "S&P"}, 10, None, today, {}, set(),
                   hours_left=10)[1] == "type_financial_skipped"   # stock tails off since Dec 4
assert edges.check({"ticker": "KXINX-30DEC05-B6000", "title": "S&P"}, 10, None, today, {},
                   {"TYPE:financial"}, hours_left=10)[1] == "auto_blocked_type_financial"
tmp = tempfile.mkdtemp()
sp = os.path.join(tmp, "s.csv")
with open(sp, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "profit_c", "cost_c", "no_count"])
    for i in range(5):
        w.writerow([f"KXINX{i}-1", "-90", "270", "3"])
edges.AUTO_BLOCK_MIN_PICKS = edges.AUTO_BLOCK_MIN_GROUP_PICKS = 5
assert "TYPE:financial" in edges.blocked_series(sp, {f"KXINX{i}": {"c": "Financials"} for i in range(5)})

# ---------------------------------------------------------------- fill quality
for n in ["LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "FILL_FILE", "CLV_FILE"]:
    setattr(kb, n, os.path.join(tmp, n + ".csv"))
two_h_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat().replace("+00:00", "Z")
ten_min_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


class FillK:
    def paged(self, path, key, params):
        assert path == "/portfolio/fills"
        return iter([
            {"fill_id": "f1", "ticker": "KXMINE-1", "side": "no", "action": "buy",
             "no_price": 88, "created_time": two_h_ago},                       # old enough: mark it
            {"fill_id": "f2", "ticker": "KXMINE-2", "outcome_side": "no",
             "yes_price_dollars": "0.1000", "created_time": ten_min_ago},       # too new: wait
            {"fill_id": "f3", "ticker": "KXNOTMINE-1", "side": "no", "action": "buy",
             "no_price": 90, "created_time": two_h_ago},                       # forgotten after a restart: still logged
            {"fill_id": "f4", "ticker": "KXMINE-3", "side": "yes", "action": "buy",
             "yes_price": 55, "created_time": two_h_ago},                      # stop loss buy: skip
        ])

    def req(self, method, path, params=None, body=None):
        return {"market": {"yes_bid": 20, "yes_ask": 22}}                     # NO now worth 79


st = {"engine_tickers": ["KXMINE-1", "KXMINE-2", "KXMINE-3"]}
assert kb.track_fills(FillK(), st) == 2
rows = list(csv.DictReader(open(kb.FILL_FILE)))
assert rows[0]["ticker"] == "KXMINE-1" and float(rows[0]["move_c"]) == -9.0, rows   # 79 - 88
assert rows[1]["ticker"] == "KXNOTMINE-1"
assert list(st["fills_pending"]) == ["f2"]
assert kb.track_fills(FillK(), st) == 0                                   # no duplicates
assert len(list(csv.DictReader(open(kb.FILL_FILE)))) == 2

# ---------------------------------------------------------------- closing line value
edges.ODDS_API_KEY = "test"
start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20)).isoformat()
st = {"clv_pending": {"KXNFLGAME-30DEC03KCLAR-LAR": {
    "sport": "americanfootball_nfl", "team": "Los Angeles Rams", "start": start,
    "fair_c": 12.0, "yes_c": 18}},
    "odds_cache": {"americanfootball_nfl": {"t": time.time(), "games": [
        {"start": start, "probs": {"Kansas City Chiefs": 0.86, "Los Angeles Rams": 0.14}}]}}}
assert kb.track_clv(st) == 1
row = list(csv.DictReader(open(kb.CLV_FILE)))[0]
assert float(row["clv_c"]) == 4.0, row                                    # sold YES at 18, closed at 14
assert st["clv_pending"] == {}

# far from start: wait; long past start: dropped
far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)).isoformat()
gone = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()
st = {"clv_pending": {"A": {"sport": "x", "team": "y", "start": far, "fair_c": 1, "yes_c": 2},
                      "B": {"sport": "x", "team": "y", "start": gone, "fair_c": 1, "yes_c": 2}}}
assert kb.track_clv(st) == 0 and list(st["clv_pending"]) == ["A"]

print("All tracking checks passed.")
