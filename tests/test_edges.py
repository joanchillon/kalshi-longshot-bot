"""Offline tests for edges.py (no network). Run: python tests/test_edges.py"""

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
import rules as _rules  # noqa: E402
assert _rules.TYPES["sports"] is None            # sports are dropped in live rules
_rules.TYPES["sports"] = {"yes": (6, 20), "cutoff_h": 4, "max_days": 7}  # keep testing the code path

today = dt.datetime.now(dt.timezone.utc).date()
tomorrow = today + dt.timedelta(days=1)
in_two_days = time.time() + 2 * 86400
iso2 = dt.datetime.fromtimestamp(in_two_days, dt.timezone.utc).isoformat()

# --- insider filter
assert edges.insider_risk({"ticker": "KXTRUMPMENTION-30DEC01-X", "title": ""})
assert edges.insider_risk({"ticker": "KXFOO-1", "title": "Will the CEO announce a merger?"})
assert not edges.insider_risk({"ticker": "KXNFLGAME-30DEC01KCLAR-KC", "title": "Kansas City wins"})

# --- auto block (thresholds shrunk so a small file can trigger it)
edges.AUTO_BLOCK_MIN_BETS = edges.AUTO_BLOCK_MIN_GROUP_BETS = 5
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, "s.csv")
with open(path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "profit_c", "cost_c"])
    for i in range(5):
        w.writerow([f"KXBAD-{i}", "-50" if i < 2 else "10", "100"])     # 5 bets, -70 net
    for i in range(4):
        w.writerow([f"KXFEW-{i}", "-300", "300"])                       # too few to judge
blocked = edges.blocked_series(path)
assert blocked == {"KXBAD", "TYPE:other"}, blocked        # all 9 bets are type "other", net loss
assert edges.check({"ticker": "KXBAD-9", "title": ""}, 10, None, today, {}, blocked)[1] == "auto_blocked"

# --- weather: base rule, forecasts can only veto (veto is off live; test the code path)
edges.WEATHER_FORECAST_VETO = True
_live_weather = edges.rules.TYPES["weather"]
edges.rules.TYPES["weather"] = {"yes": (2, 10), "cutoff_h": 1, "max_days": 2}   # code paths at 7-8c
key = f"KXHIGHNY:{tomorrow.isoformat()}"
ens = [48.0, 49.0, 49.5, 50.0, 50.0, 50.5, 51.0, 51.5, 52.0, 49.0, 50.0, 51.0]
state = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
         "ens_cache": {key: {"t": time.time(), "highs": {"gfs": ens, "ecmwf": ens + [50.0] * 5}}}}
far = {"ticker": "KXHIGHNY-30DEC02-B60.5", "strike_type": "between", "floor_strike": 60, "cap_strike": 61}
near = {"ticker": "KXHIGHNY-30DEC02-B50.5", "strike_type": "between", "floor_strike": 50, "cap_strike": 51}
# forecasts agree 60-61F is unlikely -> no veto, bet allowed (even with a tiny gap)
assert edges.check(far, 7, tomorrow, today, state, set()) == (True, "weather_ok")
# forecasts say 50-51F is likely -> veto
assert edges.check(near, 8, tomorrow, today, state, set()) == (False, "weather_forecast_veto")
# one model (ECMWF) thinks 60F -> veto
state_v = {"nws_cache": {key: {"t": time.time(), "high": 50.0}},
           "ens_cache": {key: {"t": time.time(), "highs": {"gfs": ens, "ecmwf": [60.0] * 20}}}}
assert edges.check(far, 8, tomorrow, today, state_v, set()) == (False, "weather_forecast_veto")
# no forecast data at all -> base rule still applies (no veto possible)
state_none = {"nws_cache": {key: {"t": time.time(), "high": None}},
              "ens_cache": {key: {"t": time.time(), "highs": {}}}}
assert edges.check(far, 8, tomorrow, today, state_none, set()) == (True, "weather_no_veto_data")
# Miami bias: NWS says 80, corrected to 77 -> 77-78 is likely -> veto
kmia = f"KXHIGHMIA:{tomorrow.isoformat()}"
st_mia = {"nws_cache": {kmia: {"t": time.time(), "high": 80.0}},
          "ens_cache": {kmia: {"t": time.time(), "highs": {}}}}
mia = {"ticker": "KXHIGHMIA-30DEC02-B77.5", "strike_type": "between", "floor_strike": 77, "cap_strike": 78}
assert edges.check(mia, 8, tomorrow, today, st_mia, set()) == (False, "weather_forecast_veto")
# unknown city: next day allowed on base rule, same day blocked (no local clock)
unk = {"ticker": "KXHIGHTXYZ-30DEC02-B1", "strike_type": "between", "floor_strike": 1, "cap_strike": 2}
assert edges.check(unk, 8, tomorrow, today, {}, set()) == (True, "weather_no_veto_data")
assert edges.check(unk, 8, today, today, {}, set()) == (False, "weather_same_day_cutoff")
# same day cutoff at 11am local
edges._local_hour = lambda tz: 12
assert edges.check(far, 8, today, today, state, set()) == (False, "weather_same_day_cutoff")
edges._local_hour = lambda tz: 9
k0 = f"KXHIGHNY:{today.isoformat()}"
st0 = {"nws_cache": {k0: {"t": time.time(), "high": 50.0}}, "ens_cache": {k0: {"t": time.time(), "highs": {}}}}
assert edges.check(far, 8, today, today, st0, set()) == (True, "weather_ok")
# too far ahead
assert edges.check(far, 8, today + dt.timedelta(days=4), today, state, set()) == (False, "weather_too_far")
# other weather (rain, snow): base rule
assert edges.check({"ticker": "KXRAINNYC-30DEC-5", "title": "x"}, 8, None, today, {}, set()) == (True, "weather_other")
edges.rules.TYPES["weather"] = _live_weather

# --- sports without key: old behaviour
edges.ODDS_API_KEY = ""
assert edges.check({"ticker": "KXNFLTD-30DEC03KCLAR-X", "title": "X: 2+ TDs"}, 10, None, today, {}, set(),
                   fetch_category=lambda s: {"category": "Sports", "fee_type": "quadratic"}) == (True, "sports_unchecked")

# --- sports with key: books say Rams 12%, Kalshi YES 10 -> fair, skip; YES 18 (6c above, needs 5) -> bet NO
edges.ODDS_API_KEY = "test"
st = {"odds_cache": {"americanfootball_nfl": {"t": time.time(), "games": [
    {"start": iso2, "probs": {"Kansas City Chiefs": 0.88, "Los Angeles Rams": 0.12}}]}}}
game_day = dt.datetime.fromtimestamp(in_two_days, dt.timezone.utc).date()
m = {"ticker": "KXNFLGAME-30DEC03KCLAR-LAR", "title": "Kansas City vs Los Angeles R: Los Angeles R",
     "yes_sub_title": "Los Angeles Rams"}
assert edges.check(m, 10, game_day, today, st, set()) == (False, "sports_fair_price")
assert edges.check(m, 16, game_day, today, st, set()) == (False, "sports_fair_price")   # only 4c above
assert edges.check(m, 18, game_day, today, st, set()) == (True, "sports_ok")
assert st["last_sports_match"]["team"] == "Los Angeles Rams"
# props can't be checked against moneylines -> skipped when a key is set
assert edges.check({"ticker": "KXNFLTD-30DEC03KCLAR-X", "title": "X: 2+ TDs"}, 10, None, today, st, set(),
                   fetch_category=lambda s: {"category": "Sports", "fee_type": "quadratic"})[1] == "sports_unverifiable"
# stale odds -> skip
st["odds_cache"]["americanfootball_nfl"]["t"] = time.time() - 8 * 3600
edges.fetch_odds = lambda sport, state: state["odds_cache"][sport]["games"]   # no network
assert edges.check(m, 18, game_day, today, st, set()) == (False, "sports_odds_stale")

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
                   fetch_category=lambda s: "Politics")[1] != "insider_risk"    # politics is traded now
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
import rules
_saved_other = rules.TYPES["other"]
rules.TYPES["other"] = {"yes": (6, 20), "cutoff_h": 4, "max_days": 7}   # Polymarket veto checks only
km = {"ticker": "KXCLAIMSX-30DEC03-195000",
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
        w.writerow([f"KXS{i}-1", "-276" if i < 2 else "10", "276", "3"])
b = edges.blocked_series(path2, {f"KXS{i}": {"c": "Economics"} for i in range(15)})
assert "BAND:6-10" in b and "CAT:Economics" in b, b
assert edges.check({"ticker": "KXZZ-1", "title": "x"}, 8, None, today, {}, b) == (False, "auto_blocked_price_band")
assert edges.check({"ticker": "KXZZ-1", "title": "x"}, 13, None, today, {}, b,
                   fetch_category=lambda s: "Economics") == (False, "auto_blocked_category")

# --- fee type: series where resting orders pay a fee are skipped
fee_state = {}
ok = edges.check({"ticker": "KXNBAGAME-30DEC09LALBOS-LAL", "title": "x"}, 15, today + dt.timedelta(days=9),
                 today, fee_state, set(),
                 fetch_category=lambda s: {"category": "Sports", "fee_type": "quadratic_with_maker_fees",
                                           "fee_multiplier": 1})
assert ok == (False, "maker_fee_series"), ok
assert edges.maker_fee_rate("KXNBAGAME", fee_state) == 0.0175
free_state = {}
edges.check({"ticker": "KXGASX-1", "title": "x"}, 10, None, today, free_state, set(),
            fetch_category=lambda s: {"category": "Economics", "fee_type": "quadratic"})
assert edges.maker_fee_rate("KXGASX", free_state) == 0.0
assert edges.maker_fee_rate("KXNEVERSEEN", {}) == 0.0175     # unknown -> assume the fee

# --- devig: worst case for us = highest fair probability for the longshot
w = edges.devig_worst_case({"Fav": 1.12, "Dog": 7.5})
q = [1 / 1.12, 1 / 7.5]
assert abs(w["Dog"] - max(f(q)[1] for f in (edges._devig_multiplicative, edges._devig_additive,
                                            edges._devig_power, edges._devig_shin))) < 1e-9
assert w["Dog"] >= edges._devig_multiplicative(q)[1]
for f in (edges._devig_multiplicative, edges._devig_additive, edges._devig_power, edges._devig_shin):
    assert abs(sum(f(q)) - 1) < 1e-6, f

rules.TYPES["other"] = _saved_other
print("All edge checks passed.")

# --- real thresholds: one early loss must not block a series or type
edges.AUTO_BLOCK_MIN_BETS, edges.AUTO_BLOCK_MIN_GROUP_BETS = 100, 300
p3 = os.path.join(tmp, "s3.csv")
with open(p3, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "profit_c", "cost_c", "no_count"])
    for i in range(20):
        w.writerow([f"KXHIGHNY-{i}", "-470" if i == 0 else "30", "470", "5"])
assert edges.blocked_series(p3) == set()
# politics and elections are not "insider" markets any more
assert edges.check({"ticker": "KXSENATE-30DEC-X", "title": "Will the Senate pass X?"}, 10, None, today, {}, set(),
                   fetch_category=lambda s: "Politics")[1] != "insider_risk"
print("All edge checks passed.")
# ...but one person's choices still count as insider markets
assert edges.check({"ticker": "KXTRUTHSOCIAL-30DEC-X", "title": "x"}, 10, None, today, {}, set(),
                   fetch_category=lambda s: "Politics")[1] == "insider_risk"
print("All edge checks passed.")

# --- company (single stock) markets only on their earnings day
import datetime as _dt  # noqa: E402
_d = _dt.date(2026, 11, 5)
_cal = {"2026-11-05": {"data": {"rows": [{"symbol": "MNST", "time": "time-not-supplied"}]}},
        "2026-11-04": {"data": {"rows": [{"symbol": "HOOD", "time": "time-after-hours"},
                                         {"symbol": "SBUX", "time": "time-pre-market"}]}}}
_st = {}
assert edges.reports_today("KXMNST", _st, _d, get=lambda d: _cal[d]) is True     # reports today
assert edges.reports_today("KXHOOD", _st, _d, get=lambda d: _cal[d]) is True     # reported last night
assert edges.reports_today("KXSBUX", _st, _d, get=lambda d: _cal[d]) is False    # reported yesterday morning
assert edges.reports_today("KXAMZN", {}, _d, get=lambda d: (_ for _ in ()).throw(OSError())) is None
print("All edge checks passed.")
