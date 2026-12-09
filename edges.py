"""
Extra checks that decide whether a cheap lowprob is really overpriced.

1. Insider filter: skip markets where someone often knows the answer early
   (mentions, political announcements, company news).
2. Sports: compare Kapp's YES price for a game winner with sportsbook odds
   (The Odds API, free key). Pick NO only if Kapp prices the lowprob higher
   than the books do. Sports markets that can't be checked are skipped.
3. Weather: compare daily high temperature brackets with the National Weather
   Service forecast (free, no key). Pick NO only if the forecast says the
   bracket is clearly less likely than Kapp's price.
4. Auto tuning: series that have lost money over enough settled picks are skipped.

Each check returns (ok, reason). reason is used for the scan report.
"""

import csv
import json
import datetime as dt
import math
import os
import re
import time

import requests

import models
import rules

# ---------------------------------------------------------------- settings
ODDS_API_KEY = os.environ.get("ODDS_API_KEY", "").strip()
# With a key, only sports markets that can be checked against the books are pick.
ODDS_REFRESH_HOURS = 6          # free plan: 500 requests a month, so refresh slowly...
ODDS_REFRESH_HOURS_NEAR = 1     # ...but hourly when a game starts within 12 hours
BOOK_MAX_AGE_MIN = 60           # ignore a sportsbook line not updated in the last hour
SHARP_BOOK = "pinnacle"         # sharpest line; used alone when available
SPORTS_MIN_EDGE_C = 5           # Kapp YES must be 5c above the books' (worst case) fair price
PREGAME_CUTOFF_H = 2            # stop trading a game this long before kickoff (never live)
WEATHER_MAX_DAYS_AHEAD = 2
# Auto block needs real evidence. Each loss costs about 10 wins, so with 5 picks a single
# loss used to block a whole series, category or even every weather pick.
AUTO_BLOCK_MIN_PICKS = 100       # settled picks before judging a series
AUTO_BLOCK_MIN_GROUP_PICKS = 300 # ... a category, market type or price band
AUTO_BLOCK_MAX_LOSS = -0.03     # and only if it lost more than 3% of the money staked

UA = {"User-Agent": "data-notes (personal project)"}

# ---------------------------------------------------------------- 1. insiders
INSIDER_WORDS = [
    "MENTION", " SAY ", " SAYS ", "TWEET", "TRUTH SOCIAL", "ANNOUNCE", "ENDORSE",
    "NOMINAT", "RESIGN", "PARDON", "EXECUTIVE ORDER", "PRESS CONFERENCE",
    "WHITE HOUSE", "CONGRESS", "SENATE", "SIGN THE", "SIGNED", "LAWSUIT", "INDICT",
    "FIRED", "ACQUIRE", "MERGER", "EARNINGS CALL", " CEO ", "VETO", "CABINET",
]
INSIDER_SERIES_WORDS = ["MENTION", "TRUMP", "SAY", "ANNOUNCE", "ENDORSE", "POTUS", "TRUTH", "PARDON"]
INSIDER_CATEGORIES = {"mentions", "companies"}
# politics and elections are traded on purpose now (backtest: +8.8% and +5.5%), and their
# titles are full of words like SENATE or CONGRESS, so the word check skips them
INSIDER_EXEMPT_TYPES = ("politics", "elections")


def insider_risk(m, series_only=False):
    """series_only: politics and elections skip the category and title checks, but series
    about one person's choices (endorse, announce, Trump, Truth Social) still count as
    insider markets: in the backtest they made about 0% while the rest made +5.6%."""
    series = m["ticker"].split("-")[0]
    if any(w in series for w in INSIDER_SERIES_WORDS):
        return True
    if series_only:
        return False
    if str(m.get("category", "")).lower() in INSIDER_CATEGORIES:
        return True
    text = f" {m.get('title', '')} {m.get('subtitle', '')} ".upper()
    return any(w in text for w in INSIDER_WORDS)


# ---------------------------------------------------------------- 4. auto tuning
PRICE_BANDS = [(6, 10), (11, 15), (16, 20)]  # YES price ranges, cents


def band_of(yes_c):
    for lo, hi in PRICE_BANDS:
        if lo <= yes_c <= hi + 0.99:
            return f"BAND:{lo}-{hi}"
    return None


def blocked_series(settlements_path, series_cat=None):
    """Series, Kapp categories ('CAT:Economics') and YES price bands ('BAND:lo-hi')
    with enough settled picks and a net loss."""
    series_cat = series_cat or {}
    if not os.path.exists(settlements_path):
        return set()
    stats = {}
    with open(settlements_path) as f:
        for r in csv.DictReader(f):
            profit = int(r["profit_c"])
            cost = int(r.get("cost_c") or 0)
            s = r["ticker"].split("-")[0]
            cat = (series_cat.get(s) or {}).get("c")
            keys = [s, "TYPE:" + rules.classify(s, cat or "")] + (["CAT:" + cat] if cat else [])
            try:                               # entry YES price = 100 - NO price paid
                no_count = float(r.get("no_count") or 0)
                if no_count > 0:
                    band = band_of(100 - int(r["cost_c"]) / no_count)
                    if band:
                        keys.append(band)
            except (ValueError, ZeroDivisionError):
                pass
            for key in keys:
                n, p, c = stats.get(key, (0, 0, 0))
                stats[key] = (n + 1, p + profit, c + cost)
    out = set()
    for key, (n, p, c) in stats.items():
        need = AUTO_BLOCK_MIN_PICKS if ":" not in key else AUTO_BLOCK_MIN_GROUP_PICKS
        if n >= need and c > 0 and p / c < AUTO_BLOCK_MAX_LOSS:
            out.add(key)
    return out


# ---- pick size by proven edge (option 5)
# Starting guess of our edge per pick (win rate minus price paid) for each market
# type, from the research. Real results pull the number toward what actually happens;
# PRIOR_WEIGHT is how many picks the guess counts for.
# starting guesses from the 1 year backtest (profit per $1 at our own price)
PRIOR_EDGE = {"weather": 0.011, "financial": 0.005, "published": 0.025, "published_wk": 0.0,
              "sports": 0.0, "crypto": 0.025, "other": 0.0,
              # new categories start cautious: their samples are small and from one season
              "elections": 0.015, "culture": 0.01, "tech": 0.01, "politics": 0.005}
PRIOR_WEIGHT = 60
# Year simulation from $250 (maker fills): 2% picks -> $1,235 (19% worst drop), 6% -> $998 (45%),
# 10% -> $671 (51%). Small picks let more of them run at once; with 80% allowed at risk,
# 1.5-2% picks reached ~$1,900-2,100 with a ~22-25% worst drop.
SIZE_MIN, SIZE_MAX = 0.03, 0.03          # share of equity per pick, floor and cap


def type_stats(settlements_path, series_cat=None):
    """{market type: [settled picks, sum of (win minus implied NO price)]}."""
    series_cat = series_cat or {}
    out = {}
    if not os.path.exists(settlements_path):
        return out
    with open(settlements_path) as f:
        for r in csv.DictReader(f):
            try:
                n_no = float(r.get("no_count") or 0)
                if n_no <= 0:
                    continue
                implied = int(r["cost_c"]) / (n_no * 100)
            except (ValueError, KeyError):
                continue
            s = r["ticker"].split("-")[0]
            mtype = rules.classify(s, (series_cat.get(s) or {}).get("c") or "")
            won = 1.0 if r.get("result") == "no" else 0.0
            row = out.setdefault(mtype, [0, 0.0])
            row[0] += 1
            row[1] = round(row[1] + won - implied, 4)
    return out


# Expected profit per $1 pick on real fills (Dec 2026 trade tape backtest), used to rank
# candidates by profit per dollar per day
EXPECTED_EDGE = {"politics": 0.07, "elections": 0.10}


WEATHER_MID_C = 30      # weather at or above this YES price is a middle bracket, not a tail


def expected_edge(mtype, yes_mid):
    if mtype == "weather":
        if (yes_mid or 0) >= WEATHER_MID_C:
            return 0.10                                     # middle brackets: +7% to +20% a year
        return 0.005 if (yes_mid or 0) < 5 else 0.015      # 2-5c: +0.5%, 7-8.5c: +1.5%
    if rules.mid_no(mtype, yes_mid) or (mtype == "sports" and 50 <= (yes_mid or 0) < 70):
        return 0.20                                         # cheap NO band +22% to +66%, sports favorites +20%
    return EXPECTED_EDGE.get(mtype, 0.005)


# share of balance per pick for types with a bigger proven edge (set from the walk forward
# study); every other type uses the flat SIZE_MIN..SIZE_MAX rule below
TYPE_SIZE = {}   # full year walk forward: flat 2% ended higher on the unseen half than 3%, 4% or 5%


def pick_fraction(mtype, no_price_c, stats=None):
    """Half Kelly on the edge we believe after shrinking real results toward the prior."""
    if mtype in TYPE_SIZE:
        return TYPE_SIZE[mtype]
    n, total = (stats or {}).get(mtype, [0, 0.0])
    prior = PRIOR_EDGE.get(mtype, 0.01)
    edge = (prior * PRIOR_WEIGHT + total) / (PRIOR_WEIGHT + n)
    if edge <= 0:
        return SIZE_MIN
    lose = 1 - no_price_c / 100                  # what we lose per $1 of payout
    return max(SIZE_MIN, min(SIZE_MAX, 0.5 * edge / max(lose, 0.01)))


# ---------------------------------------------------------------- 2. sports
# Kapp game winner series -> The Odds API sport key
GAME_SERIES = {
    "KXNFLGAME": "americanfootball_nfl",
    "KXNCAAFGAME": "americanfootball_ncaaf",
    "KXNBAGAME": "basketball_nba",
    "KXWNBAGAME": "basketball_wnba",
    "KXNCAAMBGAME": "basketball_ncaab",
    "KXNHLGAME": "icehockey_nhl",
    "KXMLBGAME": "baseball_mlb",
    "KXEPLGAME": "soccer_epl",
    "KXLALIGAGAME": "soccer_spain_la_liga",
    "KXSERIEAGAME": "soccer_italy_serie_a",
    "KXBUNDESLIGAGAME": "soccer_germany_bundesliga",
    "KXLIGUE1GAME": "soccer_france_ligue_one",
    "KXUCLGAME": "soccer_uefa_champs_league",
    "KXMLSGAME": "soccer_usa_mls",
    "KXLIGAPORTUGALGAME": "soccer_portugal_primeira_liga",
}
SPORT_TOKENS = [
    "NFL", "NBA", "WNBA", "NHL", "MLB", "NCAA", "EPL", "LALIGA", "SERIEA", "BUNDESLIGA",
    "LIGUE", "UCL", "UEL", "MLS", "LIGAPORTUGAL", "KNVB", "BRASILEIRO", "EREDIVISIE",
    "AFC", "FIFA", "ATP", "WTA", "ITF", "UFC", "PGA", "LPGA", "F1", "NASCAR", "CS2",
    "LOL", "DOTA", "VALORANT", "OWGAME", "CRICKET", "IPL", "BOXING", "GOLF", "TENNIS",
    "GAME", "MATCH", "SPREAD", "TOTAL", "BTTS", "FIRSTTD", "TD", "PASSTDS", "SCORE",
]


def is_sports(series):
    return series in GAME_SERIES or any(t in series for t in SPORT_TOKENS)


def _norm(name):
    name = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    drop = {"fc", "cf", "ac", "sc", "the", "club", "de", "afc"}
    return " ".join(w for w in name.split() if w not in drop)


def _same_team(a, b):
    a, b = _norm(a), _norm(b)
    return bool(a) and bool(b) and (a in b or b in a)


def _ts(iso):
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


# ---- removing the bookmaker's cut ("devig"), four standard ways.
# They agree on even games but can differ by 2+ points on lopsided ones, enough
# to fake an edge on lowprobs (seen in another public repo). We pick NO on the
# lowprob, so we keep the HIGHEST fair probability any method gives each side:
# the least favourable view for us.

def _devig_multiplicative(q):
    s = sum(q)
    return [x / s for x in q]


def _devig_additive(q):
    over = (sum(q) - 1) / len(q)
    return [max(x - over, 1e-6) for x in q]


def _devig_power(q):
    lo, hi = 1.0, 10.0                       # find k with sum(q_i^k) = 1
    for _ in range(60):
        k = (lo + hi) / 2
        if sum(x ** k for x in q) > 1:
            lo = k
        else:
            hi = k
    return [x ** ((lo + hi) / 2) for x in q]


def _devig_shin(q):
    s = sum(q)

    def probs(z):
        return [(math.sqrt(z * z + 4 * (1 - z) * x * x / s) - z) / (2 * (1 - z)) for x in q]
    lo, hi = 0.0, 0.4                        # find insider share z with sum(p) = 1
    for _ in range(60):
        z = (lo + hi) / 2
        if sum(probs(z)) > 1:
            lo = z
        else:
            hi = z
    return probs((lo + hi) / 2)


def devig_worst_case(odds_by_name):
    """{outcome: decimal odds} -> {outcome: highest fair probability across methods}."""
    names = [n for n, o in odds_by_name.items() if o and o > 1]
    if len(names) < 2:
        return {}
    q = [1 / odds_by_name[n] for n in names]
    if sum(q) <= 1:                           # no margin to remove
        return {n: x for n, x in zip(names, q)}
    results = [_devig_multiplicative(q), _devig_additive(q), _devig_power(q), _devig_shin(q)]
    return {n: max(r[i] for r in results) for i, n in enumerate(names)}


def fetch_odds(sport, state):
    """Fair win probabilities per game from the books, cached in state."""
    cache = state.setdefault("odds_cache", {})
    hit = cache.get(sport)
    if hit:
        soon = any(0 < (_ts(g["start"]) - time.time()) < 12 * 3600 for g in hit["games"])
        ttl = ODDS_REFRESH_HOURS_NEAR if soon else ODDS_REFRESH_HOURS
        if time.time() - hit["t"] < ttl * 3600:
            return hit["games"]
    r = requests.get(
        f"https://api.the-odds-api.com/v4/sports/{sport}/odds",
        # one credit: Pinnacle (sharpest book) plus three big US books as backup
        params={"apiKey": ODDS_API_KEY, "bookmakers": SHARP_BOOK + ",draftkings,fanduel,betmgm",
                "markets": "h2h", "oddsFormat": "decimal"},
        timeout=20,
    )
    if r.status_code != 200:
        raise RuntimeError(f"odds api {sport}: {r.status_code} {r.text[:100]}")
    games = []
    for ev in r.json():
        totals = {}
        books = 0
        sharp = None
        for bk in ev.get("bookmakers", []):
            for mk in bk.get("markets", []):
                if mk.get("key") != "h2h":
                    continue
                upd = mk.get("last_update") or bk.get("last_update")
                if upd and time.time() - _ts(upd) > BOOK_MAX_AGE_MIN * 60:
                    continue                       # stale line, skip this book
                fair = devig_worst_case({o["name"]: o.get("price") for o in mk["outcomes"]})
                if not fair:
                    continue
                if bk.get("key") == SHARP_BOOK:
                    sharp = fair
                books += 1
                for name, v in fair.items():
                    totals[name] = totals.get(name, 0) + v
        if sharp:
            games.append({"start": ev["commence_time"], "probs": sharp, "src": SHARP_BOOK})
        elif books:
            games.append({"start": ev["commence_time"],
                          "probs": {k: v / books for k, v in totals.items()}, "src": "avg"})
    cache[sport] = {"t": time.time(), "games": games}
    return games


def sports_check(m, series, yes_mid, ticker_date, state):
    if not ODDS_API_KEY:
        return True, "sports_unchecked"      # no key yet: old behaviour
    if series not in GAME_SERIES:
        return False, "sports_unverifiable"
    team = m.get("yes_sub_title") or m.get("title", "").split(":")[-1]
    team = team.strip()
    if not team or _norm(team) in ("tie", "draw"):
        return False, "sports_unverifiable"
    try:
        games = fetch_odds(GAME_SERIES[series], state)
    except Exception:
        return False, "sports_odds_error"
    matches = []
    for g in games:
        start = dt.datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
        if start.timestamp() < time.time() + PREGAME_CUTOFF_H * 3600:
            continue                       # kicks off soon or already live
        if ticker_date and abs((start.date() - ticker_date).days) > 1:
            continue
        for name, p in g["probs"].items():
            if _same_team(team, name):
                matches.append((p, g["start"], name))
    if len(matches) != 1:
        return False, "sports_no_match"
    age_h = (time.time() - state["odds_cache"][GAME_SERIES[series]]["t"]) / 3600
    if age_h > ODDS_REFRESH_HOURS + 0.5:
        return False, "sports_odds_stale"
    fair_c = matches[0][0] * 100
    if yes_mid >= fair_c + SPORTS_MIN_EDGE_C:
        # remembered so the engine can compare against the closing line later
        state["last_sports_match"] = {"sport": GAME_SERIES[series], "team": matches[0][2],
                                      "start": matches[0][1], "fair_c": round(fair_c, 2)}
        return True, "sports_ok"
    return False, "sports_fair_price"


CLV_WINDOW_MIN = 45             # snapshot the "closing" line in the last 45 min before start
CLV_MAX_ODDS_AGE_MIN = 15       # refresh the odds if the cached copy is older than this


def closing_prob(sport, team, start_iso, state):
    """Fair probability for `team` from the books right before the game starts
    (worst case devig, same as at entry). None if not available."""
    if not ODDS_API_KEY:
        return None
    hit = state.get("odds_cache", {}).get(sport)
    if hit and time.time() - hit["t"] > CLV_MAX_ODDS_AGE_MIN * 60:
        state["odds_cache"].pop(sport, None)          # force a fresh pull near the start
    games = fetch_odds(sport, state)
    for g in games:
        if g["start"] != start_iso:
            continue
        for name, p in g["probs"].items():
            if _same_team(team, name):
                return p
    return None


# ---------------------------------------------------------------- 3. weather
# Kapp daily high series -> settlement station, time zone, NWS bias, extra uncertainty.
# NWS bias: the NWS grid forecast runs warm at some stations (Miami about 3F,
# Central Park about 1F), so it is corrected. Denver's terrain adds uncertainty.
HIGH_SERIES = {
    "KXHIGHNY": (40.7789, -73.9692, "America/New_York", -1.0, 0.0),     # Central Park
    "KXHIGHCHI": (41.7868, -87.7522, "America/Chicago", 0.0, 0.0),      # Midway
    "KXHIGHMIA": (25.7906, -80.3164, "America/New_York", -3.0, 0.0),    # Miami Intl
    "KXHIGHAUS": (30.1831, -97.6799, "America/Chicago", 0.0, 0.0),      # Austin Bergstrom
    "KXHIGHDEN": (39.8466, -104.6562, "America/Denver", 0.0, 1.5),      # Denver Intl
    "KXHIGHPHIL": (39.8733, -75.2268, "America/New_York", 0.0, 0.0),    # Philadelphia Intl
    "KXHIGHLAX": (33.9382, -118.3866, "America/Los_Angeles", 0.0, 0.0), # LAX
    # more cities (station coordinates from the NWS climate report stations)
    "KXHIGHTATL": (33.6301, -84.4418, "America/New_York", 0.0, 0.0),    # Atlanta
    "KXHIGHTBOS": (42.3606, -71.0097, "America/New_York", 0.0, 0.0),    # Boston Logan
    "KXHIGHTDAL": (32.8968, -97.0380, "America/Chicago", 0.0, 0.0),     # Dallas DFW
    "KXHIGHTOKC": (35.3889, -97.6006, "America/Chicago", 0.0, 0.0),     # Oklahoma City
    "KXHIGHTNOLA": (29.9934, -90.2580, "America/Chicago", 0.0, 0.0),    # New Orleans
    "KXHIGHTLV": (36.0719, -115.1634, "America/Los_Angeles", 0.0, 0.0), # Las Vegas
    "KXHIGHTPHX": (33.4277, -112.0038, "America/Phoenix", 0.0, 0.0),    # Phoenix
    "KXHIGHTSFO": (37.6197, -122.3647, "America/Los_Angeles", 0.0, 0.0),# San Francisco
    "KXHIGHTSATX": (29.5443, -98.4839, "America/Chicago", 0.0, 0.0),    # San Antonio
    "KXHIGHTHOU": (29.6375, -95.2825, "America/Chicago", 0.0, 0.0),     # Houston Hobby
    "KXHIGHTDC": (38.8483, -77.0341, "America/New_York", 0.0, 0.0),     # Washington National
    "KXHIGHTSEA": (47.4447, -122.3144, "America/Los_Angeles", 0.0, 0.0),# Seattle
    "KXHIGHTEWR": (40.6827, -74.1693, "America/New_York", 0.0, 0.0),    # Newark
    "KXHIGHTMIN": (44.8831, -93.2289, "America/Chicago", 0.0, 0.0),     # Minneapolis
    "KXHIGHTTTN": (40.2767, -74.8156, "America/New_York", 0.0, 0.0),    # Trenton
    "KXHIGHTSAN": (32.7336, -117.1831, "America/Los_Angeles", 0.0, 0.0),# San Diego
}
WEATHER_PREFIXES = rules.WEATHER_PREFIXES
ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
ENSEMBLE_MODELS = "gfs_seamless,ecmwf_ifs025"   # GFS (31 members) and ECMWF (51 members)
_points = {}


def is_weather(series):
    return series.startswith(WEATHER_PREFIXES)


def nws_high(series, day, state):
    cache = state.setdefault("nws_cache", {})
    key = f"{series}:{day.isoformat()}"
    hit = cache.get(key)
    if hit and time.time() - hit["t"] < 3600:
        return hit["high"]
    lat, lon = HIGH_SERIES[series][:2]
    if series not in _points:
        p = requests.get(f"https://api.weather.gov/points/{lat},{lon}", headers=UA, timeout=20)
        p.raise_for_status()
        _points[series] = p.json()["properties"]["forecast"]
    f = requests.get(_points[series], headers=UA, timeout=20)
    f.raise_for_status()
    upd = f.json()["properties"].get("updateTime") or f.json()["properties"].get("generatedAt")
    if upd and time.time() - _ts(upd) > 6 * 3600:
        raise RuntimeError("NWS forecast older than 6 hours")
    high = None
    for per in f.json()["properties"]["periods"]:
        if per.get("isDaytime") and per["startTime"][:10] == day.isoformat():
            high = float(per["temperature"])
            break
    cache[key] = {"t": time.time(), "high": high}
    for k in [k for k, v in cache.items() if time.time() - v["t"] > 2 * 86400]:
        cache.pop(k, None)
    return high


def ensemble_highs(series, day, state):
    """Daily high from every ensemble member, per model: {"gfs": [...], "ecmwf": [...]}
    (Open-Meteo, free, no key)."""
    cache = state.setdefault("ens_cache", {})
    key = f"{series}:{day.isoformat()}"
    hit = cache.get(key)
    if hit and time.time() - hit["t"] < 3600:
        h = hit["highs"]
        return h if isinstance(h, dict) else {"gfs": h}
    lat, lon, tz = HIGH_SERIES[series][:3]
    r = requests.get(ENSEMBLE_URL, timeout=20, headers=UA, params={
        "latitude": lat, "longitude": lon, "daily": "temperature_2m_max",
        "models": ENSEMBLE_MODELS, "temperature_unit": "fahrenheit",
        "timezone": tz, "forecast_days": 4})
    r.raise_for_status()
    daily = r.json().get("daily", {})
    days = daily.get("time", [])
    highs = {"gfs": [], "ecmwf": []}
    if day.isoformat() in days:
        i = days.index(day.isoformat())
        for k2, vals in daily.items():
            if k2.startswith("temperature_2m_max") and isinstance(vals, list) and i < len(vals):
                if vals[i] is not None:
                    highs["ecmwf" if "ecmwf" in k2 else "gfs"].append(float(vals[i]))
    cache[key] = {"t": time.time(), "highs": highs}
    for k2 in [k2 for k2, v in cache.items() if time.time() - v["t"] > 2 * 86400]:
        cache.pop(k2, None)
    return highs


def _cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


# ---- model bias learned from Kapp's own settled results (leosb16's method)
PREV_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
CAL_MODELS = {"gfs": "gfs_seamless", "ecmwf": "ecmwf_ifs025"}
CAL_DAYS = 45
CAL_MIN_DAYS = 15
_MON = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def _event_day(event_ticker):
    hit = re.search(r"-(\d{2})([A-Z]{3})(\d{2})$", event_ticker or "")
    if not hit:
        return None
    try:
        return dt.date(2000 + int(hit.group(1)), _MON[hit.group(2)], int(hit.group(3)))
    except (KeyError, ValueError):
        return None


def _std_offset_hours(tz):
    from zoneinfo import ZoneInfo
    return dt.datetime(2026, 1, 15, 12, tzinfo=ZoneInfo(tz)).utcoffset().total_seconds() / 3600


def settled_highs(series, kget):
    """{date: official high} from Kapp's settled events for this series."""
    data = kget("/events", {"series_ticker": series, "status": "settled",
                            "with_nested_markets": "true", "limit": 60})
    out = {}
    for e in data.get("events", []):
        day = _event_day(e.get("event_ticker", ""))
        for mk in e.get("markets", []):
            try:
                out[day] = float(mk.get("expiration_value"))
                break
            except (TypeError, ValueError):
                continue
    out.pop(None, None)
    return out


def calibrate(series, state, kget, get=None):
    """Average error (actual minus forecast, F) of each model's day ahead forecast
    at this station, over the last ~45 settled days. Cached for a day."""
    cal = state.setdefault("wx_cal", {})
    hit = cal.get(series)
    if hit and time.time() - hit["t"] < 86400:
        return hit
    get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=30).json())
    lat, lon, tz = HIGH_SERIES[series][:3]
    actual = settled_highs(series, kget)
    if len(actual) < CAL_MIN_DAYS:
        cal[series] = {"t": time.time(), "n": len(actual)}
        return cal[series]
    start, end = min(actual), max(actual)
    d = get(PREV_RUNS_URL, {"latitude": lat, "longitude": lon,
                            "hourly": "temperature_2m_previous_day1",
                            "models": ",".join(CAL_MODELS.values()),
                            "temperature_unit": "fahrenheit", "timezone": "GMT",
                            "start_date": start.isoformat(),
                            "end_date": (end + dt.timedelta(days=1)).isoformat()})
    h = d.get("hourly", {})
    times = [dt.datetime.fromisoformat(t) for t in h.get("time", [])]
    off = _std_offset_hours(tz)
    result = {"t": time.time(), "n": 0}
    for name, model in CAL_MODELS.items():
        key = next((k for k in h if k.startswith("temperature_2m_previous_day1") and model in k), None)
        if key is None and len(CAL_MODELS) == 1:
            key = "temperature_2m_previous_day1"
        vals = h.get(key) if key else None
        if not vals:
            continue
        errs = []
        for day, act in actual.items():
            # the climate report day runs midnight to midnight local STANDARD time
            w0 = dt.datetime(day.year, day.month, day.day) - dt.timedelta(hours=off)
            w1 = w0 + dt.timedelta(hours=24)
            hours = [v for t, v in zip(times, vals) if w0 <= t < w1 and v is not None]
            if len(hours) >= 20:
                errs.append(act - max(hours))
        if len(errs) >= CAL_MIN_DAYS:
            mean_err = sum(errs) / len(errs)
            result[name] = round(mean_err, 2)
            # the station's own forecast miss size, measured (not assumed)
            result[name + "_sd"] = round((sum((e - mean_err) ** 2 for e in errs) / (len(errs) - 1)) ** 0.5, 2)
            result["n"] = max(result["n"], len(errs))
    cal[series] = result
    return result


def bracket_prob(m, mean, sigma):
    st = m.get("strike_type")
    lo, hi = m.get("floor_strike"), m.get("cap_strike")
    if st == "between" and lo is not None and hi is not None:
        return _cdf((hi + 0.5 - mean) / sigma) - _cdf((lo - 0.5 - mean) / sigma)
    if st == "greater" and lo is not None:
        return 1 - _cdf((lo + 0.5 - mean) / sigma)
    if st == "less" and hi is not None:
        return _cdf((hi - 0.5 - mean) / sigma)
    return None


# ---- weather patterns from the 1 year backtest (9,638 picks, both half-years agree)
#  * lowprobs on the HOT side of normal earn ~0 (+0.3%): heat happens more than priced
#  * cold side +1.3%, near normal +2.2%
#  * dry cities' highs +2.5%, high elevation +2.7%, above/below at YES 5-7c +2.4%
#  * humid range markets ~+0.4%
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
DRY_CITIES = ("LV", "PHX", "DEN", "LAX", "SFO", "SAN")
# cities that usually share a weather system on the same day
WEATHER_REGION = {
    "NY": "northeast", "NYC": "northeast", "BOS": "northeast", "PHIL": "northeast", "DC": "northeast",
    "EWR": "northeast", "TTN": "northeast",
    "ATL": "southeast", "MIA": "southeast",
    "NOLA": "gulf", "HOU": "gulf",
    "AUS": "plains", "DAL": "plains", "SATX": "plains", "OKC": "plains",
    "CHI": "midwest", "MIN": "midwest",
    "DEN": "mountain", "LV": "desert", "PHX": "desert",
    "LAX": "california", "SFO": "california", "SAN": "california", "SEA": "northwest",
}


def weather_region(series):
    c = city_of(series)
    return WEATHER_REGION.get(c, c) if c else None
HOT_TAIL_F = 1.0            # YES values all more than 1F above normal = hot side


def city_of(series):
    hit = re.match(r"^KX(HIGH|LOW)T?([A-Z]+)$", series)
    return hit.group(2) if hit else None


def station_for(series):
    """Coordinates for any KXHIGH*/KXLOW* series, sharing the city's high-temp station."""
    if series in HIGH_SERIES:
        return HIGH_SERIES[series]
    c = city_of(series)
    for key, val in HIGH_SERIES.items():
        if c and city_of(key) == c:
            return val
    return None


def normal_temp(series, day, state, get=None):
    """Average daily high (or low) at the station for this time of year, last 5 years."""
    st_ = station_for(series)
    if not st_ or day is None:
        return None
    kind = "max" if series.startswith("KXHIGH") else "min"
    cache = state.setdefault("wx_normals", {})
    key = f"{city_of(series)}:{kind}"
    if key not in cache:
        get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=30).json())
        end = dt.date.today() - dt.timedelta(days=7)
        d = get(ARCHIVE_URL, {"latitude": st_[0], "longitude": st_[1], "start_date": (end - dt.timedelta(days=5 * 365)).isoformat(),
                              "end_date": end.isoformat(), "daily": f"temperature_2m_{kind}",
                              "temperature_unit": "fahrenheit", "timezone": st_[2]})
        days = d.get("daily", {})
        by_doy = {}
        for t, v in zip(days.get("time", []), days.get(f"temperature_2m_{kind}", [])):
            if v is not None:
                by_doy.setdefault(dt.date.fromisoformat(t).timetuple().tm_yday, []).append(v)
        cache[key] = {str(k): round(sum(v) / len(v), 1) for k, v in by_doy.items()}
    table = cache[key]
    doy = day.timetuple().tm_yday
    vals = [table.get(str((doy + k - 1) % 366 + 1)) for k in range(-15, 16)]
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def weather_side(m, normal):
    """'hot', 'cold' or 'middle': where this market's YES values sit vs normal."""
    ys = yes_values(m)
    if not ys or normal is None:
        return None
    if m.get("strike_type") == "greater":
        lo = min(ys)
        return "hot" if lo > normal + HOT_TAIL_F else "middle"
    if m.get("strike_type") == "less":
        hi = max(ys)
        return "cold" if hi < normal - HOT_TAIL_F else "middle"
    mid = (min(ys) + max(ys)) / 2
    return "hot" if mid > normal + HOT_TAIL_F else "cold" if mid < normal - HOT_TAIL_F else "middle"


FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def day_conditions(series, day, state, get=None):
    """Forecast rain (inches) and cloud cover (%) at the station for that day, cached 3h.
    Backtest joined with real weather: dry +2.0%, rainy -0.8%; clear +2.0%, overcast -0.6%."""
    st_ = station_for(series)
    if not st_ or day is None:
        return None
    cache = state.setdefault("wx_cond", {})
    key = f"{city_of(series)}:{day.isoformat()}"
    hit = cache.get(key)
    if hit and time.time() - hit["t"] < 3 * 3600:
        return hit
    get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=20).json())
    d = get(FORECAST_URL, {"latitude": st_[0], "longitude": st_[1], "timezone": st_[2],
                           "daily": "precipitation_sum,cloud_cover_mean", "precipitation_unit": "inch",
                           "start_date": day.isoformat(), "end_date": day.isoformat()}).get("daily", {})
    try:
        hit = {"t": time.time(), "rain": float(d["precipitation_sum"][0] or 0),
               "cloud": float(d["cloud_cover_mean"][0]) if d.get("cloud_cover_mean") and d["cloud_cover_mean"][0] is not None else None}
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    cache[key] = hit
    return hit


def conditions_mult(cond):
    if not cond:
        return 1.0
    wet = cond["rain"] >= 0.1
    grey = cond["cloud"] is not None and cond["cloud"] >= 70
    if wet and grey:
        return 0.5          # rainy, overcast days: lowprobs come in more often
    if not wet and cond["cloud"] is not None and cond["cloud"] < 30:
        return 1.25         # dry, clear days: forecasts land close
    return 0.75 if (wet or grey) else 1.0


# Model check for weather middle brackets (Dec 2026 test, two years, 7,700 middle picks with a
# day-before forecast): where the market's YES price is 30+ points above the model's chance for
# the bracket, NO made +23%/+38%/+20% per $1; doubling those picks added +43%/+55%/+74% in the
# $100 sim, vs +20%/+29%/+44% for doubling a random set of the same size.
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MODEL_SIGMA_F = 3.7          # forecast miss size, fitted on the first half
MID_BOOST_GAP = 30           # YES price minus model chance, in points
MID_BOOST_FRAC = 0.09        # pick size for those (others 3%); 3x beat 2x by +29%/+36%/+41%, same worst drop


LOW_CITY_ALIAS = {"NYC": "NY"}
MODEL_SIGMA_LOW_F = 3.3       # forecast miss size for daily lows, fitted on the first half


def temp_station(series):
    """(lat, lon, tz) for a high or low temperature series, or None."""
    if series in HIGH_SERIES:
        return HIGH_SERIES[series][:3]
    if series.startswith("KXLOW"):
        c = city_of(series)
        c = LOW_CITY_ALIAS.get(c, c)
        for s, v in HIGH_SERIES.items():
            if city_of(s) == c:
                return v[:3]
    return None


def nws_day_high(series, day, state, low=False):
    """Official NWS forecast high (or low, from the night before) for that day, or None."""
    lat, lon = temp_station(series)[:2]
    urls = state.setdefault("nws_fc_url", {})
    try:
        if series not in urls:
            urls[series] = requests.get(f"https://api.weather.gov/points/{lat},{lon}", headers=UA,
                                        timeout=20).json()["properties"]["forecast"]
        r = requests.get(urls[series], headers=UA, timeout=20)
        r.raise_for_status()
        want = (day - dt.timedelta(days=1)).isoformat() if low else day.isoformat()
        for p in r.json()["properties"]["periods"]:
            if bool(p.get("isDaytime")) != low and p.get("startTime", "")[:10] == want:
                return float(p["temperature"])
    except Exception as e:
        urls.pop(series, None)
        print("nws_day_high:", series, str(e)[:120], flush=True)
    return None


def model_high(series, day, state, get=None, low=False):
    """Day's high, or low (F, local standard time day), from the Open-Meteo best forecast
    with the NWS forecast as fallback, cached 1h."""
    cache = state.setdefault("om_high", {})
    key = f"{series}:{day.isoformat()}:{'low' if low else 'high'}"
    hit = cache.get(key)
    if hit and time.time() - hit["t"] < 3600:
        return hit["high"]
    lat, lon, tz = temp_station(series)
    import zoneinfo
    off = dt.datetime(2026, 1, 15, tzinfo=zoneinfo.ZoneInfo(tz)).utcoffset()
    def _om(url, params):
        r = requests.get(url, params=params, headers=UA, timeout=20)
        r.raise_for_status()
        return r.json()
    high = None
    try:
        h = (get or _om)(FORECAST_URL, {"latitude": lat, "longitude": lon, "hourly": "temperature_2m",
                                        "temperature_unit": "fahrenheit", "timezone": "GMT", "forecast_days": 4})["hourly"]
        vals = [v for t, v in zip(h["time"], h["temperature_2m"])
                if v is not None and (dt.datetime.fromisoformat(t) + off).date() == day]
        high = (min(vals) if low else max(vals)) if len(vals) >= 20 else None
    except Exception as e:
        if time.time() - state.get("om_err_t", 0) > 3600:
            state["om_err_t"] = time.time()
            print("model_high: Open-Meteo failed, using NWS:", str(e)[:160], flush=True)
    if high is None and get is None:
        high = nws_day_high(series, day, state, low)
    cache[key] = {"t": time.time(), "high": high}
    for k in [k for k, v in cache.items() if time.time() - v["t"] > 2 * 86400]:
        cache.pop(k, None)
    return high


def model_gap(series, ticker, day, yes_mid, state, get=None):
    """Market YES price minus the model's chance for a 1F bracket (B tickers), or None."""
    m = re.search(r"-B(-?\d+(?:\.\d+)?)$", ticker or "")
    if not m or yes_mid is None or temp_station(series) is None:
        return None
    low = series.startswith("KXLOW")
    f = model_high(series, day, state, get, low=low)
    if f is None:
        return None
    b = float(m.group(1))
    sig = MODEL_SIGMA_LOW_F if low else MODEL_SIGMA_F
    # lows (Dec 3 test): YES 30+ pts above the model made +15%/+31% per $1; 9% there added
    # +12%/+7% total gains vs about 0% for a random set of the same size
    chance = (_cdf((b + 0.5 - f) / sig) - _cdf((b - 0.5 - f) / sig)) * 100
    return yes_mid - chance


def weather_size_mult(series, ticker, yes_mid, cond=None):
    """Bigger where weather has proven better, smaller where it's thin."""
    mult = conditions_mult(cond)
    shape = (ticker.rsplit("-", 1)[-1][:1] if ticker else "")
    dry = city_of(series) in DRY_CITIES
    if dry and series.startswith("KXHIGH"):
        mult *= 1.5
    if shape == "T" and yes_mid is not None and yes_mid < 7.5:
        mult *= 1.5
    if not dry and shape == "B":
        mult *= 0.5
    return mult


# ---- settlement rounding
# Some stations measure in whole degrees Celsius and the climate report converts to
# Fahrenheit and rounds again. Then only about 5 of every 9 Fahrenheit values can ever
# be reported (13C -> 55F, 14C -> 57F: 56F is impossible). We detect this per station
# from Kapp's own settled values instead of assuming it.
def _rhu(x):
    return math.floor(x + 0.5)


WHOLE_C_VALUES = {_rhu(c * 1.8 + 32) for c in range(-70, 70)}
PROFILE_MIN_DAYS = 25            # chance a normal station fakes this: (5/9)^25, about 1 in 2 million


def station_profile(series, state, kget):
    """{"whole_c": bool, "n": days seen}, cached a day."""
    prof = state.setdefault("wx_prof", {})
    hit = prof.get(series)
    if hit and time.time() - hit["t"] < 86400:
        return hit
    vals = [v for v in settled_highs(series, kget).values() if v is not None]
    ints = [_rhu(v) for v in vals]
    whole_c = len(ints) >= PROFILE_MIN_DAYS and all(k in WHOLE_C_VALUES for k in ints)
    prof[series] = {"t": time.time(), "n": len(ints), "whole_c": whole_c}
    return prof[series]


def yes_values(m, lo_bound=-60, hi_bound=140):
    """Whole degree values that make this market resolve YES."""
    st = m.get("strike_type")
    try:
        lo = float(m["floor_strike"]) if m.get("floor_strike") is not None else None
        hi = float(m["cap_strike"]) if m.get("cap_strike") is not None else None
    except (TypeError, ValueError):
        return None
    if st == "between" and lo is not None and hi is not None:
        return {k for k in range(math.ceil(lo), math.floor(hi) + 1)}
    if st == "greater" and lo is not None:
        return {k for k in range(math.floor(lo) + 1, hi_bound)}
    if st == "less" and hi is not None:
        return {k for k in range(lo_bound, math.ceil(hi))}
    return None


def impossible_yes(m, profile):
    """True when every value that pays YES can't be reported at this station."""
    if not profile or not profile.get("whole_c"):
        return False
    ys = yes_values(m)
    return bool(ys) and not (ys & WHOLE_C_VALUES)


def value_probs(mean, sigma, whole_c):
    """P(reported value = k) for a true high ~ Normal(mean, sigma), after the station's rounding."""
    out = {}
    if whole_c:
        c_mid = (mean - 32) / 1.8
        for c in range(math.floor(c_mid - 6 * sigma / 1.8) - 1, math.ceil(c_mid + 6 * sigma / 1.8) + 2):
            a, b = 32 + 1.8 * (c - 0.5), 32 + 1.8 * (c + 0.5)
            k = _rhu(c * 1.8 + 32)
            out[k] = out.get(k, 0) + _cdf((b - mean) / sigma) - _cdf((a - mean) / sigma)
    else:
        for k in range(math.floor(mean - 6 * sigma) - 1, math.ceil(mean + 6 * sigma) + 2):
            out[k] = _cdf((k + 0.5 - mean) / sigma) - _cdf((k - 0.5 - mean) / sigma)
    return out


def rounded_prob(m, mean, sigma, whole_c=False):
    ys = yes_values(m)
    if ys is None:
        return None
    vp = value_probs(mean, sigma, whole_c)
    p = sum(v for k, v in vp.items() if k in ys)
    if m.get("strike_type") == "greater":      # mass beyond the window counts too
        p += sum(v for k, v in vp.items() if k >= 140)
    return min(1.0, max(0.0, p))


def ensemble_prob(m, highs, sigma=1.5, whole_c=False):
    """Share of ensemble members in the bracket, each smoothed by a small error,
    using the station's real rounding."""
    ps = [rounded_prob(m, h, sigma, whole_c) for h in highs]
    ps = [p for p in ps if p is not None]
    return sum(ps) / len(ps) if ps else None


WEATHER_SAME_DAY_CUTOFF_HOUR = 11   # no new same day picks after 11am local (prices know the morning)


def _local_hour(tz):
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(tz)).hour
    except Exception:
        return None


# Forecast veto OFF (Dec 2026 test, 3,947 day-ahead high picks): every model or mix of
# models used as a veto lowered total profit, because the picks it skipped were winners
# too (+0.7% to +1.6%). No veto: +$27; best veto (ICON): +$24 on fewer picks.
WEATHER_FORECAST_VETO = False


def weather_check(m, series, yes_mid, ticker_date, today):
    """Weather follows the base lowprob rule. Forecasts can only BLOCK a pick,
    never trigger one: other engines' records show forecast models lose to the
    market when used as a signal (leosb16's 373 graded picks, Neel-Sh's backtest)."""
    if not series.startswith(("KXHIGH", "KXLOW")):
        return True, "weather_other"
    try:
        storm = severe_weather(series, weather_check.state)
    except Exception:
        storm = None
    if storm:
        weather_check.storms[city_of(series)] = storm
        return False, "weather_severe_warning"
    if ticker_date is None:
        return False, "weather_no_date"
    ahead = (ticker_date - today).days
    if ahead < 0 or ahead > WEATHER_MAX_DAYS_AHEAD:
        return False, "weather_too_far"
    station = HIGH_SERIES.get(series)
    if ahead == 0 and series.startswith("KXLOW"):
        return False, "weather_low_same_day"   # same-day lows were always skipped (no station in
                                               # HIGH_SERIES); kept on purpose until tested
    if ahead == 0:
        seen = same_day_reading_check(m, series, ticker_date, weather_check.state)
        if seen == "certain_no":
            return True, "weather_reading_certain_no"   # today's high already passed every YES value
        if seen == "in_play":
            return False, "weather_reading_in_play"     # temperature heading into the YES range
        hour = _local_hour(station[2]) if station else None
        if hour is None or hour >= WEATHER_SAME_DAY_CUTOFF_HOUR:
            return False, "weather_same_day_cutoff"
    try:
        side = weather_side(m, normal_temp(series, ticker_date, weather_check.state))
    except Exception:
        side = None
    if side == "hot" and yes_mid < WEATHER_MID_C:
        return False, "weather_hot_tail"       # backtest: hot side lowprobs earn ~0
    if not WEATHER_FORECAST_VETO:
        return True, "weather_ok"
    # Everything below is OFF in live since 1272e3f (Dec 1 2026; see WEATHER_FORECAST_VETO above):
    # only tests turn it on. Audits: the forecast veto vetoes nothing in production.
    if not station:
        return True, "weather_no_veto_data"    # base rule only
    state = weather_check.state
    try:
        high = nws_high(series, ticker_date, state)
    except Exception:
        high = None
    try:
        highs = ensemble_highs(series, ticker_date, state)
    except Exception:
        highs = {}
    bias, extra = station[3:]
    sigma = {0: 2.0, 1: 2.5, 2: 3.5}[ahead] + extra
    whole_c = bool(weather_check.profile and weather_check.profile.get("whole_c"))
    probs = []
    if high is not None:
        probs.append(rounded_prob(m, high + bias, sigma, whole_c))
    cal = {}
    if weather_check.kget:
        try:
            cal = calibrate(series, state, weather_check.kget)
        except Exception:
            cal = {}
    for name, members in highs.items():
        if len(members) >= 10:
            shift = cal.get(name, 0.0)               # learned station bias for this model
            sd = cal.get(name + "_sd")
            # measured miss size for this station, wider further out; never tighter than 1.5F
            sig = max(1.5, sd * {0: 0.8, 1: 1.0, 2: 1.3}[ahead]) if sd else 1.5
            probs.append(ensemble_prob(m, [x + shift for x in members], sigma=sig, whole_c=whole_c))
    probs = [p for p in probs if p is not None]
    if not probs:
        return True, "weather_no_veto_data"
    # Veto: any forecast that says this range is at least as likely as Kapp's price
    if max(probs) * 100 >= yes_mid:
        return False, "weather_forecast_veto"
    return True, "weather_ok"


weather_check.state = {}
weather_check.kget = None       # Kapp GET (path, params) -> json, set by the engine
weather_check.profile = None    # station rounding profile for the market being checked
weather_check.storms = {}       # city -> active severe warning seen this scan (for alerts)


# ---------------------------------------------------------------- 5. Polymarket
# Veto only: if a confident Polymarket match prices the lowprob at least as
# high as Kapp, skip. A weak or missing match never adds a pick.
POLY_SEARCH = "https://gamma-api.polymarket.com/public-search"
POLY_MIN_SIMILARITY = 0.6
POLY_AGREE_MARGIN_C = 1          # Polymarket YES must be at least 1c below Kapp's
STOP = {"will", "the", "be", "a", "an", "of", "in", "on", "at", "by", "for", "to", "or",
        "and", "than", "more", "less", "above", "below", "over", "under", "what", "how",
        "many", "much", "there", "is", "are", "during", "week", "ending", "this", "next"}


def _numbers(text):
    out = set()
    for raw, suffix in re.findall(r"\$?(\d[\d,]*\.?\d*)\s*([kmb]?)\b", text.lower()):
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        v *= {"k": 1e3, "m": 1e6, "b": 1e9}.get(suffix, 1)
        out.add(round(v, 2))
    return out


def _words(text):
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def _similar(a, b):
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def poly_check(m, yes_mid, state, search=None):
    cache = state.setdefault("poly_cache", {})
    t = m["ticker"]
    hit = cache.get(t)
    if hit and time.time() - hit["t"] < 3600:
        res = hit["r"]
    else:
        res = None
        title = m.get("title", "")
        try:
            data = search(title) if search else requests.get(
                POLY_SEARCH, params={"q": title[:120]}, headers=UA, timeout=15).json()
        except Exception:
            return True, "poly_unavailable"
        k_nums = _numbers(title)
        best = None
        for ev in (data or {}).get("events", []) or []:
            for pm in ev.get("markets", []) or []:
                if pm.get("closed") or not pm.get("active", True):
                    continue
                q = pm.get("question", "")
                if k_nums and not k_nums <= _numbers(q):
                    continue                      # thresholds must match exactly
                sim = _similar(title, q)
                if sim >= POLY_MIN_SIMILARITY and (best is None or sim > best[0]):
                    best = (sim, pm)
        if best:
            pm = best[1]
            bid, ask = pm.get("bestBid"), pm.get("bestAsk")
            try:
                if bid is not None and ask is not None and float(ask) > 0:
                    res = (float(bid) + float(ask)) / 2 * 100
                else:
                    res = float(json.loads(pm.get("outcomePrices", "[]"))[0]) * 100
            except (ValueError, TypeError, IndexError, json.JSONDecodeError):
                res = None
        cache[t] = {"t": time.time(), "r": res}
        for k2 in [k2 for k2, v in cache.items() if time.time() - v["t"] > 6 * 3600]:
            cache.pop(k2, None)
    if res is None:
        return True, "poly_no_match"
    if res >= yes_mid - POLY_AGREE_MARGIN_C:
        return False, "poly_disagrees"
    return True, "poly_agrees"


# ---------------------------------------------------------------- entry point
NASDAQ_EARNINGS = "https://api.nasdaq.com/api/calendar/earnings"


def reports_today(series, state, today=None, get=None):
    """True/False: does this company report earnings today (or reported last night after
    the close)? None if the calendar can't be read. Cached per day."""
    today = today or dt.datetime.now(dt.timezone.utc).astimezone(
        __import__("zoneinfo").ZoneInfo("America/New_York")).date()
    sym = series[2:] if series.startswith("KX") else series
    cache = state.setdefault("earnings_cal", {})
    get = get or (lambda d: requests.get(NASDAQ_EARNINGS, params={"date": d}, timeout=20,
                                         headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}).json())
    days = {}
    for d in (today, today - dt.timedelta(days=1)):
        key = d.isoformat()
        if key not in cache:
            try:
                rows = (get(key).get("data") or {}).get("rows") or []
            except Exception:
                return None
            cache[key] = {r.get("symbol", ""): r.get("time", "") for r in rows}
            for old in sorted(cache)[:-6]:
                cache.pop(old, None)
        days[d] = cache[key]
    t, t_prev = days[today].get(sym), days[today - dt.timedelta(days=1)].get(sym)
    return (t is not None and "after" not in t) or (t_prev is not None and "after" in t_prev)


def single_stock(series):
    import subcats
    return subcats.label(series, "financial")[1].startswith("Single stocks")


def subcats_group(series):
    import subcats
    return subcats.label(series, "financial")[0]


def last_mtype(ticker, state):
    """Market type of a ticker using the cached Kapp category."""
    series = ticker.split("-")[0]
    cat = (state.get("series_cat", {}).get(series) or {}).get("c", "")
    return rules.classify(series, cat)


def series_category(series, state, fetch):
    """Kapp's own category (e.g. Sports, Politics) and fee type for a series,
    cached for a week. `fetch` returns the series object (or just a category)."""
    cache = state.setdefault("series_cat", {})
    hit = cache.get(series)
    if hit and time.time() - hit["t"] < 7 * 86400 and "f" in hit:
        return hit["c"]
    try:
        obj = fetch(series)
    except Exception:
        return hit["c"] if hit else ""
    if isinstance(obj, dict):
        cat = str(obj.get("category") or "").strip()
        fee_type = str(obj.get("fee_type") or "").strip()
        try:
            mult = float(obj.get("fee_multiplier") or 1.0)
        except (TypeError, ValueError):
            mult = 1.0
    else:
        cat, fee_type, mult = str(obj or "").strip(), "", 1.0
    cache[series] = {"t": time.time(), "c": cat, "f": fee_type, "m": mult}
    return cat


MAKER_RATE = 0.0175              # Kapp charges makers a quarter of the 0.07 taker rate


def maker_fee_rate(series, state):
    """Fee rate a resting order pays on this series. Free on plain 'quadratic'
    series; 0.0175 x multiplier on 'quadratic_with_maker_fees'; unknown ->
    assume the fee (conservative)."""
    hit = state.get("series_cat", {}).get(series) or {}
    fee_type = hit.get("f", "")
    if fee_type in ("quadratic", "flat"):
        return 0.0
    return MAKER_RATE * float(hit.get("m", 1.0) or 1.0)


def check(m, yes_mid, ticker_date, today, state, blocked, fetch_category=None,
          hours_left=None, days_left=None):
    """Return (ok, reason) for one market that already passed the basic filters.
    hours_left: hours until the market (or its event) ends; days_left: until it closes."""
    series = m["ticker"].split("-")[0]
    if series in blocked:
        return False, "auto_blocked"
    if band_of(yes_mid) in blocked:
        return False, "auto_blocked_price_band"
    category = series_category(series, state, fetch_category) if fetch_category else ""
    fee_type = (state.get("series_cat", {}).get(series) or {}).get("f", "")
    if "maker" in fee_type:
        # resting orders pay a fee here, and the edge is too thin to pay it
        # (harry2012ka and Neel-Sh both skip these series for the same reason)
        return False, "maker_fee_series"
    if category:
        m = dict(m, category=category)
        if "CAT:" + category in blocked:
            return False, "auto_blocked_category"
    mtype = rules.classify(series, category)
    weather_check.profile = None
    if series.startswith(("KXHIGH", "KXLOW")) and weather_check.kget:
        try:
            weather_check.profile = station_profile(series, state, weather_check.kget)
        except Exception:
            weather_check.profile = None
        if impossible_yes(m, weather_check.profile):
            return True, "weather_impossible_value"   # this station can't report any YES value
    if mtype == "other" and is_sports(series):
        mtype = "sports"                 # category lookup failed but it's clearly a game
    if "TYPE:" + mtype in blocked:
        return False, f"auto_blocked_type_{mtype}"
    ok, why = rules.allows(mtype, yes_mid, hours_left, days_left, series)
    if not ok:
        return False, why
    if rules.sports_fav(mtype, yes_mid, series):
        return True, "sports_fav_ok"          # tested on every game line, no odds key needed
    # price models: the pick goes ahead only if the model also says YES is overpriced
    # (the Deribit crypto model was dropped: over a year the 251 picks it blocked won +3.4%)
    if series.startswith(rules.DROPPED):
        return False, "dropped_after_backtest"
    if rules.mid_no(mtype, yes_mid):
        # cheap NO band: tested on every market of its types, so the checks below (built for
        # 6-20c tails) don't apply. They blocked about half the band, and those picks made
        # +45%/+31%/+28% (indexes and currencies) and +33%/+12%/+118% (Trump, mention series)
        if rules.is_touch(series, mtype):
            return False, "touch_market"
        if mtype == "crypto" and not m.get("ticker", "").rsplit("-", 1)[-1].startswith("T"):
            return False, "crypto_not_threshold"         # ranges: -9% in the band too
        return True, "mid_no_ok"
    # patterns from the 1 year backtest, each with a reason it should last:
    if mtype == "crypto" and yes_mid < 8:
        # crypto and commodities swing hard, so their cheapest tails do hit (5-7c: -2.0% / -0.7%,
        # while 8-10c made +6.2% / +4.3%)
        return False, "volatile_too_cheap"
    if series.startswith(("KXAAAGAS", "KXGAS")) and today is not None and today.weekday() in (1, 2, 3):
        # pump prices move midweek and sit still on weekends: Tue-Thu -0.4%, Fri +8.2%, weekend +7.4%
        return False, "gas_midweek"
    if mtype == "financial" and not single_stock(series):
        # real trade tape: indexes -3.5%, currencies -2.3%, yields -5.8% once fills are real;
        # single stocks +6.3% in both halves
        return False, "financial_not_single_stock"
    if mtype == "financial":
        # these company markets (daily users, store counts, sales) settle on the earnings report.
        # Full year real fills: on the report day 11 picks, 0 lost, +17.5%; other days -16.9%
        reports = reports_today(series, state)
        if not reports:
            return False, "stock_not_earnings_day" if reports is False else "stock_earnings_unknown"
    if mtype == "financial" and subcats_group(series) == "Stocks" and ticker_date and today \
            and (ticker_date - today).days >= 1:
        # stocks overnight can gap on news: 1 day ahead -5.2% (both halves), same day +2.6%
        return False, "stocks_not_same_day"
    if rules.is_touch(series, mtype):
        return False, "touch_market"
    if mtype == "crypto" and not m.get("ticker", "").rsplit("-", 1)[-1].startswith("T"):
        # year backtest: above/below markets +3.1%, ranges +0.7%, monthly max/min "touch" markets -20%
        return False, "crypto_not_threshold"
    if models.stock_symbols(series):
        p = models.stock_prob(m, series, hours_left, state, get=check.http_get)
        if p is not None:
            if p * 100 <= yes_mid - STOCK_MARGIN_C:
                return True, "stock_model_ok"
            return False, "stock_model_veto"
    if models.gas_kind(series):
        p = models.gas_prob(m, series, ticker_date, today, state, fetch=check.aaa_fetch)
        if p is not None:
            if p * 100 <= yes_mid - GAS_MARGIN_C:
                return True, "gas_model_ok"
            return False, "gas_model_veto"
    if insider_risk(m, series_only=mtype in INSIDER_EXEMPT_TYPES):
        return False, "insider_risk"
    if category.lower() == "sports" and not is_weather(series):
        if ticker_date is not None and ticker_date <= today and not ODDS_API_KEY:
            return False, "sports_game_day_no_kickoff_time"
        return sports_check(m, series, yes_mid, ticker_date, state)
    if is_weather(series):
        weather_check.state = state
        return weather_check(m, series, yes_mid, ticker_date, today)
    if is_sports(series) and category.lower() not in ("", "sports"):
        pass                                   # Kapp says it's not sports
    elif is_sports(series):
        # Same day games are only allowed when the exact kickoff is known (odds
        # key), and then only until PREGAME_CUTOFF_H before it. Never live:
        # live prices know the score, the engine does not.
        if ticker_date is not None and ticker_date <= today and not ODDS_API_KEY:
            return False, "sports_game_day_no_kickoff_time"
        return sports_check(m, series, yes_mid, ticker_date, state)
    return poly_check(m, yes_mid, state, search=check.poly_search)


check.poly_search = None        # tests can plug in a fake search
check.http_get = None           # tests can plug in fake Deribit responses
check.aaa_fetch = None          # tests can plug in a fake AAA page
CRYPTO_MARGIN_C = 3             # crypto model must say YES is at least 3c overpriced
GAS_MARGIN_C = 2
STOCK_MARGIN_C = 3               # stock model must say YES is at least 3c overpriced


# ================================================================ being faster than other YES buyers
# 1. Live station readings for same-day weather (aviationweather.gov, free, every ~hour)
METAR_URL = "https://aviationweather.gov/api/data/metar"
STATION_ICAO = {
    "NY": "KNYC", "NYC": "KNYC", "CHI": "KMDW", "MIA": "KMIA", "AUS": "KAUS", "DEN": "KDEN",
    "PHIL": "KPHL", "LAX": "KLAX", "ATL": "KATL", "BOS": "KBOS", "DAL": "KDFW", "OKC": "KOKC",
    "NOLA": "KMSY", "LV": "KLAS", "PHX": "KPHX", "SFO": "KSFO", "SATX": "KSAT", "HOU": "KHOU",
    "DC": "KDCA", "SEA": "KSEA", "EWR": "KEWR", "MIN": "KMSP", "TTN": "KTTN", "SAN": "KSAN",
}
APPROACH_F = 2          # a high-temp bracket within 2F above today's high so far is in play
PEAK_HOUR = 16          # highs usually set by 4pm local


def high_so_far(series, state, get=None):
    """Highest reading today (local standard-time day) at the settlement station, in F."""
    city = city_of(series)
    icao = STATION_ICAO.get(city or "")
    st_ = station_for(series)
    if not icao or not st_:
        return None
    off = _std_offset_hours(st_[2])
    now_std = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=off)
    day0 = dt.datetime(now_std.year, now_std.month, now_std.day, tzinfo=dt.timezone.utc) - dt.timedelta(hours=off)
    cache = state.setdefault("metar", {})
    hit = cache.get(icao)
    # a reading cached before local midnight is yesterday's high: never reuse it for the new day
    if hit and time.time() - hit["t"] < 600 and hit.get("day0") == day0.isoformat():
        return hit["high"]
    get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=15).json())
    obs = get(METAR_URL, {"ids": icao, "format": "json", "hours": 30})
    temps, obs_t = [], []
    for o in obs if isinstance(obs, list) else []:
        try:
            t = dt.datetime.fromtimestamp(int(o["obsTime"]), dt.timezone.utc)
            c = float(o["temp"])
        except (KeyError, TypeError, ValueError):
            continue
        obs_t.append(int(o["obsTime"]))
        if t >= day0:
            temps.append(c * 9 / 5 + 32)
    high = round(max(temps), 1) if temps else None
    # research logs only (SK-2, SK-3): today's low and the newest reading times, from the same answer
    cache[icao] = {"t": time.time(), "high": high, "day0": day0.isoformat(),
                   "low": round(min(temps), 1) if temps else None, "obs": sorted(set(obs_t))[-8:]}
    return high


def metar_cached(series, state):
    """Research logs only: the readings high_so_far already holds for the city's station today
    ({"high", "low", "obs", ...}), or None. Reads the cache only: never fetches anything."""
    city = city_of(series)
    icao = STATION_ICAO.get(city or "")
    st_ = station_for(series)
    if not icao or not st_:
        return None
    off = _std_offset_hours(st_[2])
    now_std = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=off)
    day0 = dt.datetime(now_std.year, now_std.month, now_std.day, tzinfo=dt.timezone.utc) - dt.timedelta(hours=off)
    hit = (state.get("metar") or {}).get(icao)
    if not hit or hit.get("day0") != day0.isoformat():
        return None
    return hit


def same_day_reading_check(m, series, ticker_date, state):
    """('certain_no' | 'in_play' | None) for a same-day high-temperature market."""
    if not series.startswith("KXHIGH") or ticker_date is None:
        return None
    st_ = station_for(series)
    if not st_:
        return None
    local = dt.datetime.now(dt.timezone.utc).astimezone(__import__("zoneinfo").ZoneInfo(st_[2]))
    if local.date() != ticker_date:
        return None
    try:
        h = high_so_far(series, state)
    except Exception:
        return None
    ys = yes_values(m)
    if h is None or not ys:
        return None
    if h >= max(ys) + 1.5:
        return "certain_no"         # the high is already past every YES value
    if local.hour < PEAK_HOUR and min(ys) - APPROACH_F <= h < max(ys) + 1.5:
        return "in_play"            # temperature is heading into the YES range
    return None


# 2. Stand aside when new information lands
# GFS/GEFS runs land about 3.5h after 00/06/12/18Z; NWS point forecasts refresh around them.
MODEL_DROPS_UTC = [(3, 30), (9, 30), (15, 30), (21, 30)]
QUIET_BEFORE_MIN, QUIET_AFTER_MIN = 10, 25


def in_news_window(mtype, series, when=None):
    when = when or dt.datetime.now(dt.timezone.utc)
    mins = when.hour * 60 + when.minute
    if mtype == "weather":
        for h, mi in MODEL_DROPS_UTC:
            d = (mins - (h * 60 + mi)) % 1440
            if d <= QUIET_AFTER_MIN or d >= 1440 - QUIET_BEFORE_MIN:
                return "weather_model_update"
    if series.startswith(("KXAAAGAS", "KXGAS")):
        et = when.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York"))
        if 0 <= et.hour < 4:
            return "gas_daily_update"            # AAA posts the new average overnight
    return None


# 3. Read the order book before posting: stacked YES buyers = pressure building
YES_PRESSURE_RATIO = 3.0
YES_PRESSURE_MIN = 200


def _levels(side):
    out = []
    for lv in side or []:
        try:
            p, q = float(lv[0]), float(lv[1])
        except (TypeError, ValueError, IndexError):
            continue
        out.append((p * 100 if p < 1 else p, q))
    return out


def book_features(orderbook):
    """Depth near the top of each side and their ratio, for the pick feature log.
    The API answers {"orderbook_fp": {"yes_dollars": ..., "no_dollars": ...}}; older answers
    used {"orderbook": {"yes": ..., "no": ...}}. Reading only "orderbook" left these columns
    empty in every pick_features.csv and scan_log.csv row (data audit A3, 8 Dec 2026)."""
    orderbook = orderbook or {}
    ob = orderbook.get("orderbook_fp") or orderbook.get("orderbook") or orderbook
    yes = _levels(ob.get("yes") or ob.get("yes_dollars"))
    no = _levels(ob.get("no") or ob.get("no_dollars"))
    out = {"book_yes_top3": "", "book_no_top3": "", "book_ratio": ""}
    if yes:
        by = max(p for p, _ in yes)
        out["book_yes_top3"] = round(sum(q for p, q in yes if p >= by - 3))
    if no:
        bn = max(p for p, _ in no)
        out["book_no_top3"] = round(sum(q for p, q in no if p >= bn - 3))
    if yes and no:
        out["book_ratio"] = round(out["book_yes_top3"] / max(out["book_no_top3"], 1), 2)
    return out


def yes_pressure(orderbook):
    """True when YES bids near the top outweigh NO bids near the top by 3x or more.
    Known (data audit A3, 8 Dec 2026): this reads only the old "orderbook" key, so with the
    current "orderbook_fp" answer it never fires. Left as is on purpose: making it fire is a
    strategy change (more skipped picks) and needs Joan's yes; see book_features."""
    ob = orderbook.get("orderbook", orderbook) or {}
    yes = _levels(ob.get("yes") or ob.get("yes_dollars"))
    no = _levels(ob.get("no") or ob.get("no_dollars"))
    if not yes or not no:
        return False
    by, bn = max(p for p, _ in yes), max(p for p, _ in no)
    dy = sum(q for p, q in yes if p >= by - 3)
    dn = sum(q for p, q in no if p >= bn - 3)
    return dy >= YES_PRESSURE_MIN and dy >= YES_PRESSURE_RATIO * max(dn, 1)


# ================================================================ alarms
# Severe weather: the National Weather Service's active warnings at the station.
# Backtest: rainy and stormy days were our worst weather days (-0.8%), so skip them.
NWS_ALERTS = "https://api.weather.gov/alerts/active"
SEVERE_EVENTS = ("Hurricane", "Tropical Storm", "Tornado", "Severe Thunderstorm", "Blizzard",
                 "Winter Storm Warning", "Ice Storm", "Extreme Heat", "Excessive Heat", "High Wind Warning",
                 "Storm Surge", "Extreme Cold")


def severe_weather(series, state, get=None):
    """Name of an active severe warning at this city's station, or None. Cached 30 min."""
    st_ = station_for(series)
    if not st_:
        return None
    cache = state.setdefault("nws_alerts", {})
    key = city_of(series)
    hit = cache.get(key)
    if hit and time.time() - hit["t"] < 1800:
        return hit["event"]
    get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=15).json())
    d = get(NWS_ALERTS, {"point": f"{st_[0]:.4f},{st_[1]:.4f}"})
    event = None
    for f in d.get("features", []):
        name = (f.get("properties") or {}).get("event", "")
        if any(x.lower() in name.lower() for x in SEVERE_EVENTS):
            event = name
            break
    cache[key] = {"t": time.time(), "event": event}
    return event


def market_shock(state, get=None):
    """'BTC -9% in 24h' style text when crypto or stocks just moved a lot, else None.
    Alert only: our tests found nervous markets were BETTER for these picks (+3.2% vs +1.3%)."""
    cache = state.setdefault("shock", {})
    if cache and time.time() - cache.get("t", 0) < 1800:
        return cache.get("msg")
    msg = None
    try:
        rows = models.yahoo_series("BTC-USD", get, rng="5d")
        if len(rows) > 25:
            chg = rows[-1][1] / rows[-25][1] - 1
            if abs(chg) >= 0.08:
                msg = f"Bitcoin {chg:+.0%} in 24h"
        vix = models.yahoo_series("^VIX", get, rng="5d")
        if not msg and len(vix) > 8 and vix[-1][1] >= 30 and vix[-1][1] / vix[0][1] >= 1.3:
            msg = f"VIX jumped to {vix[-1][1]:.0f}"
    except Exception:
        pass
    state["shock"] = {"t": time.time(), "msg": msg}
    return msg
