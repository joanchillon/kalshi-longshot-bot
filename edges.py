"""
Extra checks that decide whether a cheap longshot is really overpriced.

1. Insider filter: skip markets where someone often knows the answer early
   (mentions, political announcements, company news).
2. Sports: compare Kalshi's YES price for a game winner with sportsbook odds
   (The Odds API, free key). Bet NO only if Kalshi prices the longshot higher
   than the books do. Sports markets that can't be checked are skipped.
3. Weather: compare daily high temperature brackets with the National Weather
   Service forecast (free, no key). Bet NO only if the forecast says the
   bracket is clearly less likely than Kalshi's price.
4. Auto tuning: series that have lost money over enough settled bets are skipped.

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

# ---------------------------------------------------------------- settings
ODDS_API_KEY = os.environ.get("ODDS_API_KEY", "").strip()
# With a key, only sports markets that can be checked against the books are bet.
ODDS_REFRESH_HOURS = 6          # free plan: 500 requests a month, so refresh slowly...
ODDS_REFRESH_HOURS_NEAR = 1     # ...but hourly when a game starts within 12 hours
BOOK_MAX_AGE_MIN = 60           # ignore a sportsbook line not updated in the last hour
SHARP_BOOK = "pinnacle"         # sharpest line; used alone when available
SPORTS_MIN_EDGE_C = 3           # Kalshi YES must be 3c above the books' fair price
PREGAME_CUTOFF_H = 2            # stop betting a game this long before kickoff (never live)
WEATHER_MIN_EDGE_C = 5          # Kalshi YES must be 5c above the forecast probability
WEATHER_MAX_DAYS_AHEAD = 2
AUTO_BLOCK_MIN_BETS = 5         # need this many settled bets before judging a series or category

UA = {"User-Agent": "kalshi-longshot-bot (personal project)"}

# ---------------------------------------------------------------- 1. insiders
INSIDER_WORDS = [
    "MENTION", " SAY ", " SAYS ", "TWEET", "TRUTH SOCIAL", "ANNOUNCE", "ENDORSE",
    "NOMINAT", "RESIGN", "PARDON", "EXECUTIVE ORDER", "PRESS CONFERENCE",
    "WHITE HOUSE", "CONGRESS", "SENATE", "SIGN THE", "SIGNED", "LAWSUIT", "INDICT",
    "FIRED", "ACQUIRE", "MERGER", "EARNINGS CALL", " CEO ", "VETO", "CABINET",
]
INSIDER_SERIES_WORDS = ["MENTION", "TRUMP", "SAY", "ANNOUNCE", "ENDORSE", "POTUS"]
INSIDER_CATEGORIES = {"politics", "mentions", "elections", "companies"}


def insider_risk(m):
    series = m["ticker"].split("-")[0]
    if any(w in series for w in INSIDER_SERIES_WORDS):
        return True
    if str(m.get("category", "")).lower() in INSIDER_CATEGORIES:
        return True
    text = f" {m.get('title', '')} {m.get('subtitle', '')} ".upper()
    return any(w in text for w in INSIDER_WORDS)


# ---------------------------------------------------------------- 4. auto tuning
PRICE_BANDS = [(6, 10), (11, 15), (16, 20)]  # YES price ranges, cents
AUTO_BLOCK_MIN_BAND_BETS = 15


def band_of(yes_c):
    for lo, hi in PRICE_BANDS:
        if lo <= yes_c <= hi + 0.99:
            return f"BAND:{lo}-{hi}"
    return None


def blocked_series(settlements_path, series_cat=None):
    """Series, Kalshi categories ('CAT:Economics') and YES price bands ('BAND:lo-hi')
    with enough settled bets and a net loss."""
    series_cat = series_cat or {}
    if not os.path.exists(settlements_path):
        return set()
    stats = {}
    with open(settlements_path) as f:
        for r in csv.DictReader(f):
            profit = int(r["profit_c"])
            s = r["ticker"].split("-")[0]
            n, p = stats.get(s, (0, 0))
            stats[s] = (n + 1, p + profit)
            cat = (series_cat.get(s) or {}).get("c")
            if cat:
                n, p = stats.get("CAT:" + cat, (0, 0))
                stats["CAT:" + cat] = (n + 1, p + profit)
            try:                               # entry YES price = 100 - NO price paid
                no_count = float(r.get("no_count") or 0)
                if no_count > 0:
                    band = band_of(100 - int(r["cost_c"]) / no_count)
                    if band:
                        n, p = stats.get(band, (0, 0))
                        stats[band] = (n + 1, p + profit)
            except (ValueError, ZeroDivisionError):
                pass
    out = set()
    for key, (n, p) in stats.items():
        need = AUTO_BLOCK_MIN_BAND_BETS if key.startswith("BAND:") else AUTO_BLOCK_MIN_BETS
        if n >= need and p < 0:
            out.add(key)
    return out


# ---------------------------------------------------------------- 2. sports
# Kalshi game winner series -> The Odds API sport key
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
                inv = {o["name"]: 1 / o["price"] for o in mk["outcomes"] if o.get("price")}
                s = sum(inv.values())
                if s <= 0:
                    continue
                fair = {name: v / s for name, v in inv.items()}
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
                matches.append(p)
    if len(matches) != 1:
        return False, "sports_no_match"
    age_h = (time.time() - state["odds_cache"][GAME_SERIES[series]]["t"]) / 3600
    if age_h > ODDS_REFRESH_HOURS + 0.5:
        return False, "sports_odds_stale"
    fair_c = matches[0] * 100
    if yes_mid >= fair_c + SPORTS_MIN_EDGE_C:
        return True, "sports_ok"
    return False, "sports_fair_price"


# ---------------------------------------------------------------- 3. weather
# Kalshi daily high series -> settlement station, time zone, NWS bias, extra uncertainty.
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
}
WEATHER_PREFIXES = ("KXHIGH", "KXLOW", "KXRAIN", "KXSNOW", "KXTEMP", "KXWIND")
WEATHER_NWS_ONLY_EDGE_C = 8     # stricter when the ensemble is unavailable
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


def ensemble_prob(m, highs, sigma=1.5):
    """Share of ensemble members in the bracket, each smoothed by a small error."""
    ps = [bracket_prob(m, h, sigma) for h in highs]
    ps = [p for p in ps if p is not None]
    return sum(ps) / len(ps) if ps else None


def weather_check(m, series, yes_mid, ticker_date, today):
    if series not in HIGH_SERIES or ticker_date is None:
        return False, "weather_unverifiable"
    ahead = (ticker_date - today).days
    if ahead < 0 or ahead > WEATHER_MAX_DAYS_AHEAD:
        return False, "weather_too_far"
    state = weather_check.state
    try:
        high = nws_high(series, ticker_date, state)
    except Exception:
        high = None
    try:
        highs = ensemble_highs(series, ticker_date, state)
    except Exception:
        highs = {}
    bias, extra = HIGH_SERIES[series][3:]
    sigma = {0: 2.0, 1: 2.5, 2: 3.5}[ahead] + extra
    probs = []
    if high is not None:
        probs.append(bracket_prob(m, high + bias, sigma))
    for members in highs.values():
        if len(members) >= 10:
            probs.append(ensemble_prob(m, members))
    probs = [p for p in probs if p is not None]
    if not probs:
        return False, "weather_forecast_error"
    if len(probs) < 2:
        return False, "weather_one_model_only"     # one model alone is not market grade
    # every model must say the bracket is clearly overpriced
    need = WEATHER_MIN_EDGE_C if len(probs) >= 3 else WEATHER_NWS_ONLY_EDGE_C
    if yes_mid >= max(probs) * 100 + need:
        return True, f"weather_ok_{len(probs)}_models"
    return False, "weather_fair_price"


weather_check.state = {}


# ---------------------------------------------------------------- 5. Polymarket
# Veto only: if a confident Polymarket match prices the longshot at least as
# high as Kalshi, skip. A weak or missing match never adds a bet.
POLY_SEARCH = "https://gamma-api.polymarket.com/public-search"
POLY_MIN_SIMILARITY = 0.6
POLY_AGREE_MARGIN_C = 1          # Polymarket YES must be at least 1c below Kalshi's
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
def series_category(series, state, fetch):
    """Kalshi's own category for a series (e.g. Sports, Politics), cached for a week."""
    cache = state.setdefault("series_cat", {})
    hit = cache.get(series)
    if hit and time.time() - hit["t"] < 7 * 86400:
        return hit["c"]
    try:
        cat = (fetch(series) or "").strip()
    except Exception:
        return ""
    cache[series] = {"t": time.time(), "c": cat}
    return cat


def check(m, yes_mid, ticker_date, today, state, blocked, fetch_category=None):
    """Return (ok, reason) for one market that already passed the basic filters."""
    series = m["ticker"].split("-")[0]
    if series in blocked:
        return False, "auto_blocked"
    if band_of(yes_mid) in blocked:
        return False, "auto_blocked_price_band"
    category = series_category(series, state, fetch_category) if fetch_category else ""
    if category:
        m = dict(m, category=category)
        if "CAT:" + category in blocked:
            return False, "auto_blocked_category"
    if insider_risk(m):
        return False, "insider_risk"
    if category.lower() == "sports" and not is_weather(series):
        if ticker_date is not None and ticker_date <= today and not ODDS_API_KEY:
            return False, "sports_game_day_no_kickoff_time"
        return sports_check(m, series, yes_mid, ticker_date, state)
    if is_weather(series):
        weather_check.state = state
        return weather_check(m, series, yes_mid, ticker_date, today)
    if is_sports(series) and category.lower() not in ("", "sports"):
        pass                                   # Kalshi says it's not sports
    elif is_sports(series):
        # Same day games are only allowed when the exact kickoff is known (odds
        # key), and then only until PREGAME_CUTOFF_H before it. Never live:
        # live prices know the score, the bot does not.
        if ticker_date is not None and ticker_date <= today and not ODDS_API_KEY:
            return False, "sports_game_day_no_kickoff_time"
        return sports_check(m, series, yes_mid, ticker_date, state)
    return poly_check(m, yes_mid, state, search=check.poly_search)


check.poly_search = None        # tests can plug in a fake search
