"""Offline tests for edges.py (no network). Run: python tests/test_edges.py"""

import csv
import datetime as dt
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import edges  # noqa: E402

today = dt.datetime.now(dt.timezone.utc).date()
tomorrow = today + dt.timedelta(days=1)
in_two_days = time.time() + 2 * 86400
iso2 = dt.datetime.fromtimestamp(in_two_days, dt.timezone.utc).isoformat()

# --- insider filter
assert edges.insider_risk({"ticker": "KXTRUMPMENTION-30DEC01-X", "title": ""})
assert edges.insider_risk({"ticker": "KXFOO-1", "title": "Will the CEO announce a merger?"})
assert not edges.insider_risk({"ticker": "KXNFLGAME-30DEC01KCLAR-KC", "title": "Kansas City wins"})

# --- auto block
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, "s.csv")
with open(path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "profit_c"])
    for i in range(8):
        w.writerow([f"KXBAD-{i}", "-50" if i < 2 else "10"])     # 8 bets, -40 net
    for i in range(3):
        w.writerow([f"KXFEW-{i}", "-300"])                       # too few to judge
blocked = edges.blocked_series(path)
assert blocked == {"KXBAD"}, blocked
assert edges.check({"ticker": "KXBAD-9", "title": ""}, 10, None, today, {}, blocked)[1] == "auto_blocked"

# --- weather: forecast high 50F tomorrow, bracket 60-61 is very unlikely, 50-51 is likely
state = {"nws_cache": {f"KXHIGHNY:{tomorrow.isoformat()}": {"t": time.time(), "high": 50.0}}}
far = {"ticker": f"KXHIGHNY-30DEC02-B60.5", "strike_type": "between", "floor_strike": 60, "cap_strike": 61}
near = {"ticker": f"KXHIGHNY-30DEC02-B50.5", "strike_type": "between", "floor_strike": 50, "cap_strike": 51}
ok, why = edges.check(far, 10, tomorrow, today, state, set())
assert ok and why == "weather_ok", why
ok, why = edges.check(near, 10, tomorrow, today, state, set())
assert not ok and why == "weather_fair_price", why
ok, why = edges.check({"ticker": "KXHIGHXYZ-30DEC02-B1", "strike_type": "between"}, 10, tomorrow, today, state, set())
assert why == "weather_unverifiable"

# --- sports without key: old behaviour
edges.ODDS_API_KEY = ""
assert edges.check({"ticker": "KXNFLTD-30DEC03KCLAR-X", "title": "X: 2+ TDs"}, 10, None, today, {}, set()) == (True, "sports_unchecked")

# --- sports with key: books say Rams 20%, Kalshi YES 10 -> fair, skip; Kalshi YES 30 -> overpriced, bet NO
edges.ODDS_API_KEY = "test"
st = {"odds_cache": {"americanfootball_nfl": {"t": time.time(), "games": [
    {"start": iso2, "probs": {"Kansas City Chiefs": 0.8, "Los Angeles Rams": 0.2}}]}}}
game_day = dt.datetime.fromtimestamp(in_two_days, dt.timezone.utc).date()
m = {"ticker": "KXNFLGAME-30DEC03KCLAR-LAR", "title": "Kansas City vs Los Angeles R: Los Angeles R",
     "yes_sub_title": "Los Angeles Rams"}
assert edges.check(m, 10, game_day, today, st, set()) == (False, "sports_fair_price")
assert edges.check(m, 30, game_day, today, st, set()) == (True, "sports_ok")
# props can't be checked against moneylines -> skipped when a key is set
assert edges.check({"ticker": "KXNFLTD-30DEC03KCLAR-X", "title": "X: 2+ TDs"}, 10, None, today, st, set())[1] == "sports_unverifiable"
# stale odds -> skip
st["odds_cache"]["americanfootball_nfl"]["t"] = time.time() - 8 * 3600
edges.fetch_odds = lambda sport, state: state["odds_cache"][sport]["games"]   # no network
assert edges.check(m, 30, game_day, today, st, set()) == (False, "sports_odds_stale")

# same day: without a key, skipped; with a key, allowed only 2h+ before kickoff
edges.ODDS_API_KEY = ""
assert edges.check({"ticker": "KXLIGAPORTUGALGAME-30DEC01BENFAM-FAM", "title": "Famalicao"},
                   13, today, today, {}, set()) == (False, "sports_game_day_no_kickoff_time")
edges.ODDS_API_KEY = "test"
def game_in(hours):
    start = dt.datetime.fromtimestamp(time.time() + hours * 3600, dt.timezone.utc)
    return {"odds_cache": {"soccer_portugal_primeira_liga": {"t": time.time(), "games": [
        {"start": start.isoformat(), "probs": {"Benfica": 0.75, "Famalicao": 0.10, "Draw": 0.15}}]}}}, start.date()
fam = {"ticker": "KXLIGAPORTUGALGAME-30DEC01BENFAM-FAM", "title": "Benfica vs Famalicao: Famalicao",
       "yes_sub_title": "Famalicao"}
st5, d5 = game_in(5)
assert edges.check(fam, 15, d5, d5, st5, set()) == (True, "sports_ok")            # 5h before kickoff
st1, d1 = game_in(1)
assert edges.check(fam, 15, d1, d1, st1, set()) == (False, "sports_no_match")     # 1h before: too late
stl, dl = game_in(-0.5)
assert edges.check(fam, 15, dl, dl, stl, set()) == (False, "sports_no_match")     # live: never

# Kalshi says Sports even when the name has no sports word -> must go through the sportsbook check
cup = {"ticker": "KXDFBPOKALADVANCE-30DEC09BMUBSC-BSC", "title": "Hertha To Advance"}
assert edges.check(cup, 15, today + dt.timedelta(days=3), today, {}, set(),
                   fetch_category=lambda s: "Sports")[1] == "sports_unverifiable"
# Kalshi says Politics -> insider filter
assert edges.check({"ticker": "KXFOO-1", "title": "x"}, 10, None, today, {}, set(),
                   fetch_category=lambda s: "Politics") == (False, "insider_risk")
# category is cached: second call doesn't fetch
st = {}
calls = []
edges.check({"ticker": "KXECON-1", "title": "x"}, 10, None, today, st, set(), fetch_category=lambda s: calls.append(s) or "Economics")
edges.check({"ticker": "KXECON-2", "title": "x"}, 10, None, today, st, set(), fetch_category=lambda s: calls.append(s) or "Economics")
assert calls == ["KXECON"], calls

# --- Polymarket veto
def fake_poly(price_yes, question):
    return lambda q: {"events": [{"markets": [{"question": question, "active": True, "closed": False,
                                               "bestBid": price_yes - 0.01, "bestAsk": price_yes + 0.01}]}]}
km = {"ticker": "KXJOBLESSCLAIMS-30DEC03-195000",
      "title": "Will initial jobless claims be above 195,000 for the week ending Dec 3?"}
same_q = "Will initial jobless claims be above 195k for the week ending December 3?"
edges.check.poly_search = fake_poly(0.06, same_q)          # Polymarket 6c vs Kalshi 15c: agrees
assert edges.check(km, 15, None, today, {}, set()) == (True, "poly_agrees")
edges.check.poly_search = fake_poly(0.20, same_q)          # Polymarket 20c: disagrees -> skip
assert edges.check(km, 15, None, today, {}, set()) == (False, "poly_disagrees")
edges.check.poly_search = fake_poly(0.30, same_q.replace("195k", "210k"))   # different threshold: no match
assert edges.check(km, 15, None, today, {}, set()) == (True, "poly_no_match")
edges.check.poly_search = fake_poly(0.30, "Will Bitcoin hit 195k this year?")  # unrelated: no match
assert edges.check(km, 15, None, today, {}, set()) == (True, "poly_no_match")
def boom(q):
    raise RuntimeError("down")
edges.check.poly_search = boom                              # Polymarket down: never blocks
assert edges.check(km, 15, None, today, {}, set()) == (True, "poly_unavailable")
edges.check.poly_search = None

print("All edge checks passed.")
