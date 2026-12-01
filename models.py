"""
Price models for market types where math has a real chance against the market.

Each model returns the probability that a Kalshi market settles YES, or None
when its data is unavailable. edges.py uses them as a gate: a NO bet on a
longshot goes ahead only if the model also says YES is overpriced by a margin.
Models never trigger bets on their own (other bots' records show that fails).

  crypto   Deribit index price + DVOL (the options market's expected volatility),
           lognormal with volatility widened 25% for crypto's fat tails.
  gas      AAA national averages (today, yesterday, week ago) -> drift and a
           conservative day to day error; for gas and diesel markets.
"""

import datetime as dt
import math
import re
import time

import requests

UA = {"User-Agent": "kalshi-longshot-bot (personal project)"}

# ---------------------------------------------------------------- shared math


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def strike_prob(m, cdf):
    """P(YES) for a Kalshi market from a CDF of the settlement value.
    Uses the market's strike_type / floor_strike / cap_strike (continuous values)."""
    st = m.get("strike_type")
    lo, hi = m.get("floor_strike"), m.get("cap_strike")
    try:
        lo = float(lo) if lo is not None else None
        hi = float(hi) if hi is not None else None
    except (TypeError, ValueError):
        return None
    if st == "between" and lo is not None and hi is not None:
        return max(0.0, cdf(hi) - cdf(lo))
    if st == "greater" and lo is not None:
        return 1 - cdf(lo)
    if st == "less" and hi is not None:
        return cdf(hi)
    return None


# ---------------------------------------------------------------- crypto
DERIBIT = "https://www.deribit.com/api/v2/public"
CRYPTO_CURRENCY = {"KXBTC": "BTC", "KXETH": "ETH"}     # series prefix -> Deribit currency
FAT_TAIL = 1.25                                       # widen implied volatility by 25%
CRYPTO_CACHE_S = 120


def crypto_currency(series):
    for prefix, cur in CRYPTO_CURRENCY.items():
        if series.startswith(prefix):
            return cur
    return None


def crypto_inputs(cur, state, get=None):
    """(spot, annual vol) for BTC or ETH, cached two minutes."""
    get = get or (lambda url, params: requests.get(url, params=params, headers=UA, timeout=15).json())
    cache = state.setdefault("crypto_cache", {})
    hit = cache.get(cur)
    if hit and time.time() - hit["t"] < CRYPTO_CACHE_S:
        return hit["spot"], hit["vol"]
    spot = get(f"{DERIBIT}/get_index_price", {"index_name": f"{cur.lower()}_usd"})["result"]["index_price"]
    end = int(time.time() * 1000)
    data = get(f"{DERIBIT}/get_volatility_index_data",
               {"currency": cur, "start_timestamp": end - 6 * 3600 * 1000,
                "end_timestamp": end, "resolution": "3600"})["result"]["data"]
    close = float(data[-1][4])
    vol = close / 100 if close > 5 else close          # DVOL is quoted in percent
    cache[cur] = {"t": time.time(), "spot": float(spot), "vol": vol}
    return float(spot), vol


def crypto_prob(m, series, hours_left, state, get=None):
    """P(YES) for a crypto price level/range market settling in `hours_left`."""
    cur = crypto_currency(series)
    if not cur or hours_left is None or hours_left <= 0:
        return None
    try:
        spot, vol = crypto_inputs(cur, state, get)
    except Exception:
        return None
    t = hours_left / (24 * 365)
    sig = vol * FAT_TAIL * math.sqrt(t)
    if sig <= 0:
        return None

    def cdf(k):                                       # P(price at settlement <= k)
        if k <= 0:
            return 0.0
        return _ncdf((math.log(k / spot) + 0.5 * sig * sig) / sig)
    return strike_prob(m, cdf)


# ---------------------------------------------------------------- stock indexes
# Same lognormal math as crypto: index level from Yahoo, expected movement from the
# matching volatility index (VIX is the S&P 500's "DVOL"). VIX is quoted over calendar
# time, so calendar hours are the right clock even over weekends (it stays cautious).
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
STOCK_INDEX = {"KXINX": ("^GSPC", "^VIX"), "KXNASDAQ100": ("^NDX", "^VXN"),
               "KXDOW": ("^DJI", "^VXD"), "KXRUT": ("^RUT", "^RVX")}
STOCK_FAT_TAIL = 1.15
STOCK_CACHE_S = 300
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def stock_symbols(series):
    for prefix, syms in STOCK_INDEX.items():
        if series.startswith(prefix):
            return syms
    return None


def yahoo_series(symbol, get=None, rng="5d"):
    """[(unix ts, close)] hourly from Yahoo, oldest first."""
    get = get or (lambda url, params: requests.get(url, params=params, headers=BROWSER, timeout=15).json())
    d = get(YAHOO + requests.utils.quote(symbol), {"interval": "1h", "range": rng})
    r = d["chart"]["result"][0]
    closes = r["indicators"]["quote"][0]["close"]
    return [(t, c) for t, c in zip(r.get("timestamp", []), closes) if c is not None]


def stock_inputs(series, state, get=None):
    syms = stock_symbols(series)
    cache = state.setdefault("stock_cache", {})
    hit = cache.get(syms[0])
    if hit and time.time() - hit["t"] < STOCK_CACHE_S:
        return hit["spot"], hit["vol"]
    spot = yahoo_series(syms[0], get)[-1][1]
    vol = yahoo_series(syms[1], get)[-1][1] / 100
    cache[syms[0]] = {"t": time.time(), "spot": spot, "vol": vol}
    return spot, vol


def lognormal_prob(m, spot, vol, hours_left, widen):
    t = hours_left / (24 * 365)
    sig = vol * widen * math.sqrt(t)
    if sig <= 0 or spot <= 0:
        return None

    def cdf(k):
        if k <= 0:
            return 0.0
        return _ncdf((math.log(k / spot) + 0.5 * sig * sig) / sig)
    return strike_prob(m, cdf)


def stock_prob(m, series, hours_left, state, get=None):
    """P(YES) for an S&P, Nasdaq, Dow or Russell level/range market."""
    if not stock_symbols(series) or hours_left is None or hours_left <= 0:
        return None
    try:
        spot, vol = stock_inputs(series, state, get)
    except Exception:
        return None
    return lognormal_prob(m, spot, vol, hours_left, STOCK_FAT_TAIL)


# ---------------------------------------------------------------- gas and diesel
AAA_URL = "https://gasprices.aaa.com/"
GAS_SERIES = {"KXAAAGAS": "regular", "KXGAS": "regular", "KXDIESEL": "diesel"}
GAS_MIN_DAILY_SD = 0.008       # dollars: at least 0.8c of uncertainty per day
GAS_SD_WIDEN = 1.5             # conservative
GAS_CACHE_S = 3 * 3600


def gas_kind(series):
    for prefix, kind in GAS_SERIES.items():
        if series.startswith(prefix):
            return kind
    return None


def parse_aaa(html):
    """{'regular': (current, yesterday, week_ago), 'diesel': (...)} from AAA's page.
    Rows look like 'Current Avg. $3.145 $3.628 $3.984 $3.730 $2.545'
    (columns: Regular, Mid-Grade, Premium, Diesel, E85)."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    rows = {}
    for label, key in (("Current Avg.", "cur"), ("Yesterday Avg.", "yday"), ("Week Ago Avg.", "week")):
        hit = re.search(re.escape(label) + r"((?:\s*\$\d+\.\d+){5})", text)
        if not hit:
            return None
        vals = [float(v) for v in re.findall(r"\$(\d+\.\d+)", hit.group(1))]
        rows[key] = vals
    return {"regular": (rows["cur"][0], rows["yday"][0], rows["week"][0]),
            "diesel": (rows["cur"][3], rows["yday"][3], rows["week"][3])}


def gas_inputs(state, fetch=None):
    fetch = fetch or (lambda: requests.get(AAA_URL, headers=UA, timeout=20).text)
    hit = state.get("aaa_cache")
    if hit and time.time() - hit["t"] < GAS_CACHE_S:
        return hit["v"]
    v = parse_aaa(fetch())
    if v:
        state["aaa_cache"] = {"t": time.time(), "v": v}
    return v


def gas_prob(m, series, ticker_date, today, state, fetch=None):
    """P(YES) for an AAA gas/diesel price market settling on `ticker_date`."""
    kind = gas_kind(series)
    if not kind or ticker_date is None:
        return None
    days = (ticker_date - today).days
    if days < 1:
        return None                                   # today's print may already be out
    try:
        v = gas_inputs(state, fetch)
    except Exception:
        return None
    if not v:
        return None
    cur, yday, week = v[kind]
    d1 = cur - yday
    dw = (cur - week) / 7
    drift = 0.5 * d1 + 0.5 * dw
    sd_day = max(GAS_MIN_DAILY_SD, abs(d1 - dw) + 0.004)
    mean = cur + drift * days
    sd = sd_day * math.sqrt(days) * GAS_SD_WIDEN

    def cdf(k):
        return _ncdf((k - mean) / sd)
    return strike_prob(m, cdf)
