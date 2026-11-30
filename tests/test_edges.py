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
    for i in range(5):
        w.writerow([f"KXBAD-{i}", "-50" if i < 2 else "10"])     # 5 bets, -70 net
    for i in range(4):
        w.writerow([f"KXFEW-{i}", "-300"])                       # too few to judge
blocked = edges.blocked_series(path)
assert blocked == {"KXBAD"}, blocked
assert edges.check({"ticker": "KXBAD-9", "title": ""}, 10, None, today, {}, blocked)[1] == "auto_blocked"

# --- weather: NWS 50F tomorrow + GFS ensemble around 50F
key = f"KXHIGHNY:{tomorrow.isoformat()}"
ens = [48.0, 49.0, 49.5, 50.0, 50.0, 50.5, 51.0, 51.5, 52.0, 49.0, 50.0, 51.0]
state = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
         "ens_cache": {key: {"t": time.time(), "highs": ens}}}
far = {"ticker": "KXHIGHNY-30DEC02-B60.5", "strike_type": "between", "floor_strike": 60, "cap_strike": 61}
near = {"ticker": "KXHIGHNY-30DEC02-B50.5", "strike_type": "between", "floor_strike": 50, "cap_strike": 51}
assert edges.check(far, 10, tomorrow, today, state, set()) == (True, "weather_ok_2_models")
# three models (NWS + GFS + ECMWF): 5c edge is enough
state3 = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
          "ens_cache": {key: {"t": time.time(), "highs": {"gfs": ens, "ecmwf": ens + [50.0] * 5}}}}
assert edges.check(far, 6, tomorrow, today, state3, set()) == (True, "weather_ok_3_models")
# ECMWF disagrees (thinks 60F) -> skip
state3d = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
           "ens_cache": {key: {"t": time.time(), "highs": {"gfs": ens, "ecmwf": [60.0] * 20}}}}
assert edges.check(far, 10, tomorrow, today, state3d, set()) == (False, "weather_fair_price")
assert edges.check(near, 10, tomorrow, today, state, set()) == (False, "weather_fair_price")
# models disagree: ensemble says 60-61 is likely -> skip even though NWS says no
state_dis = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
             "ens_cache": {key: {"t": time.time(), "highs": [60.0] * 12}}}
assert edges.check(far, 10, tomorrow, today, state_dis, set()) == (False, "weather_fair_price")
# only one model available -> never bet
state_nws = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
             "ens_cache": {key: {"t": time.time(), "highs": {"gfs": [], "ecmwf": []}}}}
assert edges.check(far, 15, tomorrow, today, state_nws, set()) == (False, "weather_one_model_only")
# Miami bias: NWS says 80, corrected to 77 -> bracket 77-78 is likely, not a NO bet
kmia = f"KXHIGHMIA:{tomorrow.isoformat()}"
st_mia = {"nws_cache": {kmia: {"t": time.time(), "high": 80.0}},
          "ens_cache": {kmia: {"t": time.time(), "highs": {"gfs": [77.0] * 12}}}}
mia = {"ticker": "KXHIGHMIA-30DEC02-B77.5", "strike_type": "between", "floor_strike": 77, "cap_strike": 78}
assert edges.check(mia, 15, tomorrow, today, st_mia, set()) == (False, "weather_fair_price")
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

# --- price band tuning
path2 = os.path.join(tmp, "s2.csv")
with open(path2, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "profit_c", "cost_c", "no_count"])
    for i in range(15):                      # 15 bets bought at NO 95 (YES 5): net loss
        w.writerow([f"KXS{i}-1", "-100" if i < 2 else "10", "276", "3"])
b = edges.blocked_series(path2, {f"KXS{i}": {"c": "Economics"} for i in range(15)})
assert "BAND:6-10" in b and "CAT:Economics" in b, b
assert edges.check({"ticker": "KXZZ-1", "title": "x"}, 8, None, today, {}, b) == (False, "auto_blocked_price_band")
assert edges.check({"ticker": "KXZZ-1", "title": "x"}, 13, None, today, {}, b,
                   fetch_category=lambda s: "Economics") == (False, "auto_blocked_category")

print("All edge checks passed.")
