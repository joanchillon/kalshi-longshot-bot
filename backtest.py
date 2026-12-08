"""Replay the engine's rules on Kapp's settled markets from the last BT_DAYS days.

Public data only, no keys. For each settled market it walks the hourly price history,
finds the first hour our rules would have bought NO, and scores it against the result.
Writes data/backtest.md and data/backtest_picks.csv.

What it can and can't replay:
  * price band, spread, 24h volume, per type timing, fee series skip, one pick per event: yes
  * crypto price model: yes (Deribit history)
  * weather forecast veto, sports sharp odds check, Polymarket veto, gas model: no
    (no free history), so those types show the plain lowprob rule only.
"""
import csv, datetime as dt, gzip, hashlib, json, math, os, random, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
import requests

import engine as kb
import endpoints
import edges, models, rules

BASE = os.environ.get("BT_BASE", endpoints.API + "/trade-api/v2")
DAYS = int(os.environ.get("BT_DAYS", "30"))
# a slice of the past: from BT_FROM days ago to BT_TO days ago (lets GitHub run slices in parallel)
FROM_DAYS = int(os.environ.get("BT_FROM", str(DAYS)))
TO_DAYS = int(os.environ.get("BT_TO", "0"))
PART = os.environ.get("BT_PART", "")
MAX_MINUTES = float(os.environ.get("BT_MAX_MINUTES", "0"))   # stop and save before GitHub's time limit
STARTED = time.time()
# BT_ALL=1: test every category, even ones the live engine skips (politics, entertainment, ...)
ALL = os.environ.get("BT_ALL") == "1"
PER_CAT = int(os.environ.get("BT_PER_CAT", "2500"))
DEFAULT_RULE = {"yes": (6, 20), "cutoff_h": 4, "max_days": 7}
# BT_LONG=1: let event categories (elections, culture, tech, politics, other) pick up to 60 days out
LONG = os.environ.get("BT_LONG") == "1"
# BT_MVE=1: test Kapp's parlay/combo markets (KXMVE...), which the live engine skips today
MVE = os.environ.get("BT_MVE") == "1"
# BT_WIDE=1: record the first entry in EACH price band (YES 2-4, 5-7, 8-10, 11-15, 16-20, 21-30c)
# for every market, with take-profit times, so price/timing/sizing ideas can be tested locally
WIDE = os.environ.get("BT_WIDE") == "1"
WIDE_BANDS = [(2, 4.5), (5, 7.5), (8, 10.5), (11, 15.5), (16, 20.5), (21, 30)]
TP_LEVELS = (97, 98, 99)
if WIDE:
    for _t in ("weather", "crypto", "financial", "published", "published_wk", "elections", "culture", "tech"):
        if rules.TYPES.get(_t):
            rules.TYPES[_t] = dict(rules.TYPES[_t], yes=(2, 30), cutoff_h=0.5)
    kb.YES_MIN, kb.YES_MAX, kb.MIN_NET_RETURN = 2, 30, 0.005
# BT_MAKERFEE=1: also test series that charge makers a fee (the live engine skips them today)
MAKERFEE = os.environ.get("BT_MAKERFEE") == "1"
# BT_RULES: JSON overrides for rule types, to test ideas, e.g. {"weather": {"yes": [2, 10]}}
# BT_TRADES=1: check fills against the real trade tape (who bought YES, at what price, when)
TRADES = os.environ.get("BT_TRADES") == "1"
# BT_MAX_SPREAD: allow wider bid/ask gaps than the live engine (to test wide-spread markets)
if os.environ.get("BT_MAX_SPREAD"):
    kb.MAX_SPREAD = int(os.environ["BT_MAX_SPREAD"])
RULES_OVERRIDE = json.loads(os.environ.get("BT_RULES") or "{}")
SPORTS_ALL = bool(RULES_OVERRIDE.pop("_sports_all", False))   # include player props and every sports series
if RULES_OVERRIDE:
    for _t, _o in RULES_OVERRIDE.items():
        rules.TYPES[_t] = dict(rules.TYPES.get(_t) or DEFAULT_RULE, **{k: (tuple(v) if k == "yes" else v) for k, v in _o.items()})
    kb.YES_MIN = min([kb.YES_MIN] + [r["yes"][0] for r in rules.TYPES.values() if r])
    kb.YES_MAX = max([kb.YES_MAX] + [r["yes"][1] for r in rules.TYPES.values() if r])
LONG_TYPES = ("elections", "culture", "tech", "politics", "mentions", "other", "skip", "econ_release")
MAX_MARKETS = int(os.environ.get("BT_MAX_MARKETS", "200000"))
MAX_SPORTS = int(os.environ.get("BT_MAX_SPORTS", "100000"))
THREADS = int(os.environ.get("BT_THREADS", "12"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_local = threading.local()
CALLS = {"n": 0}
LOCK = threading.Lock()


def _session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
    return _local.s


def get(path, params=None, base=BASE):
    for attempt in range(5):
        CALLS["n"] += 1
        r = _session().get(base + path, params=params, timeout=30)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(1.5 * 2 ** attempt)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{path} -> {r.status_code} {r.text[:200]}")
        return r.json()
    raise RuntimeError(f"{path} kept failing")


def paged(path, key, params, limit):
    params, n = dict(params), 0
    while n < limit:
        d = get(path, params)
        for it in d.get(key, []):
            n += 1
            yield it
        if not d.get("cursor"):
            return
        params["cursor"] = d["cursor"]


def ohlc(c, field, which="close"):
    v = c.get(field)
    if isinstance(v, dict):
        return kb.cents(v, which) if v.get(which) is not None or v.get(which + "_dollars") is not None else None
    return None


SERIES = {}
def series_info(s):
    if s not in SERIES:
        try:
            o = get(f"/series/{s}").get("series", {})
        except RuntimeError:
            o = {}
        SERIES[s] = (str(o.get("category") or ""), str(o.get("fee_type") or ""))
    return SERIES[s]


# ---- Deribit history for the crypto model
DERIBIT = "https://www.deribit.com/api/v2/public"
CRYPTO_HIST = {}
def crypto_hist(cur, t0, t1):
    with LOCK:
        return _crypto_hist(cur, t0, t1)


def _crypto_hist(cur, t0, t1):
    if cur in CRYPTO_HIST:
        return CRYPTO_HIST[cur]
    spot, vol = {}, {}
    ms0, ms1 = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
    step = 20 * 86400 * 1000
    a = ms0
    while a < ms1:
        b = min(a + step, ms1)
        d = requests.get(f"{DERIBIT}/get_tradingview_chart_data",
                         params={"instrument_name": f"{cur}-PERPETUAL", "start_timestamp": a,
                                 "end_timestamp": b, "resolution": "60"}, timeout=30).json()["result"]
        for ts, c in zip(d.get("ticks", []), d.get("close", [])):
            spot[ts // 3600000] = c
        d = requests.get(f"{DERIBIT}/get_volatility_index_data",
                         params={"currency": cur, "start_timestamp": a, "end_timestamp": b,
                                 "resolution": "3600"}, timeout=30).json()["result"]
        for row in d.get("data", []):
            vol[row[0] // 3600000] = row[4]
        a = b
    CRYPTO_HIST[cur] = (spot, vol)
    return spot, vol


def crypto_model_prob(m, series, when, hours_left):
    cur = models.crypto_currency(series)
    spot, vol = crypto_hist(cur, T0 - dt.timedelta(days=9), T1)
    h = int(when.timestamp()) // 3600
    sp = next((spot[h - i] for i in range(4) if h - i in spot), None)
    vv = next((vol[h - i] for i in range(4) if h - i in vol), None)
    if sp is None or vv is None:
        return None
    fake = lambda url, params: ({"result": {"index_price": sp}} if "index_price" in url
                                else {"result": {"data": [[0, 0, 0, 0, vv]]}})
    return models.crypto_prob(m, series, hours_left, {}, get=fake)


STOCK_HIST = {}
def stock_hist(sym):
    with LOCK:
        if sym not in STOCK_HIST:
            try:
                rows = models.yahoo_series(sym, rng="2y")
            except Exception as e:
                print("yahoo failed", sym, e)
                rows = []
            STOCK_HIST[sym] = {t // 3600: c for t, c in rows}
        return STOCK_HIST[sym]


def stock_model_prob(m, series, when, hours_left):
    idx, vix = models.stock_symbols(series)
    a, b = stock_hist(idx), stock_hist(vix)
    h = int(when.timestamp()) // 3600
    sp = next((a[h - i] for i in range(72) if h - i in a), None)     # last close (weekends too)
    vv = next((b[h - i] for i in range(72) if h - i in b), None)
    if sp is None or vv is None:
        return None
    return models.lognormal_prob(m, sp, vv / 100, hours_left, models.STOCK_FAT_TAIL)


# ---- replay one market
DATA_VERSION = "bt-v2"                     # price cache version (bump when cached data changes meaning)


def run_id():
    """Everything needed to reproduce this run: code version, settings, dates, data version."""
    keys = ("BT_DAYS", "BT_TO", "BT_TRADES", "BT_MAX_SPREAD", "BT_RULES", "BT_ALL", "BT_LONG",
            "BT_MVE", "BT_WIDE", "BT_MAKERFEE", "BT_PARTS")
    return {"commit": os.environ.get("GITHUB_SHA", "")[:7] or "local",
            "run": os.environ.get("GITHUB_RUN_ID", ""),
            "data_version": DATA_VERSION,
            "from_days_ago": FROM_DAYS,
            "to_days_ago": TO_DAYS,
            "settings": {k: os.environ[k] for k in keys if os.environ.get(k)}}


def run_id_line(n_kept, n_live):
    return (f"Run: `{json.dumps(run_id(), sort_keys=True)}`  \n"
            f"Rows: {n_kept} picks replayed, {n_live} under today's rules.\n")


def window(m, mtype):
    close = kb.parse_ts(m["close_time"])
    ends = [close]
    for key in ("expected_expiration_time", "expiration_time"):
        if m.get(key):
            try:
                ends.append(kb.parse_ts(m[key]))
            except ValueError:
                pass
    rule = rules.TYPES[mtype]
    start = max(kb.parse_ts(m.get("open_time") or m["close_time"]),
                close - dt.timedelta(days=rule["max_days"] + 1))
    return start, min(ends)


BATCH = {}          # ticker -> candles, filled by fetch_batch

# ---- saved price history: past prices never change, so each run only fetches what's new
CACHE_DIR = os.environ.get("BT_CACHE", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".btcache"))
HIST_LIST_MAX_AGE = 7 * 86400          # re-list a series in Kapp's archive once a week
CACHE = {"candles": {}, "lists": {}, "trades": {}}
CACHE_LOCK = threading.Lock()


def _cache_path(name):
    return os.path.join(CACHE_DIR, f"{name}_part{PART or 'all'}.json.gz")


def load_cache():
    for name in CACHE:
        try:
            with gzip.open(_cache_path(name), "rt") as f:
                CACHE[name] = json.load(f)
        except (OSError, ValueError, EOFError):   # a cut-off run can leave a half-written cache
            CACHE[name] = {}
    print("cache:", {k: len(v) for k, v in CACHE.items()}, flush=True)


def save_cache():
    os.makedirs(CACHE_DIR, exist_ok=True)
    with CACHE_LOCK:
        snap = {name: dict(data) for name, data in CACHE.items()}
    for name, data in snap.items():
        with gzip.open(_cache_path(name), "wt") as f:
            json.dump(data, f, separators=(",", ":"))


def compact(candles):
    """Keep only what the replay reads: [end ts, YES bid, YES ask, volume]."""
    out = []
    for c in candles:
        out.append([int(c["end_period_ts"]), ohlc(c, "yes_bid"), ohlc(c, "yes_ask"), kb.num(c, "volume")])
    return out


def expand(rows):
    return [{"end_period_ts": t, "volume": v, "yes_bid": {"close": b}, "yes_ask": {"close": a}}
            for t, b, a, v in rows]


def cached_candles(ticker, a, b):
    hit = CACHE["candles"].get(ticker)
    if not hit or hit["w"][0] > a or hit["w"][1] < b:
        return None
    if hit.get("skip"):
        return []                         # never came near our price range in that window
    return [c for c in expand(hit["c"]) if a < c["end_period_ts"] <= b + 3600]


def store_candles(ticker, a, b, candles):
    rows = compact(candles)
    mids = [(r[1] + r[2]) / 2 for r in rows if r[1] and r[2]]
    # Skip only markets that never had a price. The old rule also skipped markets whose YES
    # never fell below 30c, which on a later run silently dropped favorites that went on to
    # win (our losing NO picks) from the band and sports tests. Cache key bumped to bt-v2.
    entry = {"w": [a, b], "skip": 1} if not mids else {"w": [a, b], "c": rows}
    with CACHE_LOCK:
        CACHE["candles"][ticker] = entry


def fetch_batch(group):
    """One call for up to 100 markets (Kapp's batch candlestick endpoint)."""
    if not group:
        return
    wins = [window(m, t) for m, t, _ in group]
    params = {"market_tickers": ",".join(m["ticker"] for m, _, _ in group),
              "start_ts": int(min(w[0] for w in wins).timestamp()),
              "end_ts": int(max(w[1] for w in wins).timestamp()), "period_interval": 60}
    try:
        d = get("/markets/candlesticks", params)
    except RuntimeError as e:
        print("batch failed:", str(e)[:120], flush=True)
        return
    for row in d.get("markets", []) or []:
        tk = row.get("market_ticker") or row.get("ticker")
        if tk:
            BATCH[tk] = row.get("candlesticks") or []


def fetch_events(group):
    """One call for several whole events: every market's history in each (works across markets
    the per-market batch can't serve)."""
    evs = sorted({m.get("event_ticker") for m, _, _ in group if m.get("event_ticker")})
    if not evs:
        return
    wins = [window(m, t) for m, t, _ in group]
    params = {"event_tickers": ",".join(evs),
              "start_ts": int(min(w[0] for w in wins).timestamp()),
              "end_ts": int(max(w[1] for w in wins).timestamp()), "period_interval": 60}
    for path in ("/events/candlesticks", "/historical/events/candlesticks"):
        try:
            d = get(path, params)
        except RuntimeError as e:
            EVENT_STATS[path + " failed"] = EVENT_STATS.get(path + " failed", 0) + 1
            if EVENT_STATS[path + " failed"] <= 3:
                print(path, "failed:", str(e)[:150], flush=True)
            continue
        got = 0
        for ev in d.get("events", []) or []:
            for tk, cs in zip(ev.get("market_tickers") or [], ev.get("market_candlesticks") or []):
                if cs:
                    BATCH.setdefault(tk, cs)
                    got += 1
        EVENT_STATS[path + " markets"] = EVENT_STATS.get(path + " markets", 0) + got
        if got:
            return


EVENT_STATS = {}


def event_batches(todo):
    """Whole events grouped so each call stays under ~9,000 candles and 20 events."""
    by_ev = {}
    for x in todo:
        by_ev.setdefault(x[0].get("event_ticker") or x[0]["ticker"], []).append(x)
    group, cost, n_ev = [], 0, 0
    for ev, xs in sorted(by_ev.items(), key=lambda kv: kv[1][0][0]["close_time"]):
        a = min(window(x[0], x[1])[0] for x in xs)
        b = max(window(x[0], x[1])[1] for x in xs)
        c = len(xs) * 3 * ((b - a).total_seconds() / 3600 + 1)   # events hold unlisted markets too
        if group and (cost + c > 9000 or n_ev >= 20):
            yield group
            group, cost, n_ev = [], 0, 0
        group += xs
        cost += c
        n_ev += 1
    if group:
        yield group


def batches(todo):
    """Groups of markets whose windows overlap, under 100 markets and 9,000 candles."""
    todo = sorted(todo, key=lambda x: x[0]["close_time"])
    group, lo, hi = [], None, None
    for x in todo:
        a, b = window(x[0], x[1])
        nlo, nhi = min(lo or a, a), max(hi or b, b)
        hours = (nhi - nlo).total_seconds() / 3600 + 1
        if group and (len(group) >= 100 or hours * (len(group) + 1) > 9000):
            yield group
            group, nlo, nhi = [], a, b
        group.append(x)
        lo, hi = nlo, nhi
    if group:
        yield group


def replay(m, mtype, series, fee_rate):
    close = kb.parse_ts(m["close_time"])
    ends = [close]
    for key in ("expected_expiration_time", "expiration_time"):
        if m.get(key):
            try:
                ends.append(kb.parse_ts(m[key]))
            except ValueError:
                pass
    end = min(ends)
    rule = rules.TYPES[mtype]
    start = max(kb.parse_ts(m.get("open_time") or m["close_time"]), close - dt.timedelta(days=rule["max_days"] + 1))
    params = {"start_ts": int(start.timestamp()), "end_ts": int(end.timestamp()), "period_interval": 60}
    candles = cached_candles(m["ticker"], params["start_ts"], params["end_ts"])
    from_cache = candles is not None
    if candles is None and m["ticker"] in BATCH:
        candles = [c for c in BATCH.pop(m["ticker"])
                   if params["start_ts"] < int(c["end_period_ts"]) <= params["end_ts"] + 3600]
    try:
        if candles is None and m.get("_arch"):
            raise RuntimeError("archived")       # skip the live address, it can't serve these
        if candles is None:
            candles = get(f"/series/{series}/markets/{m['ticker']}/candlesticks", params).get("candlesticks", [])
    except RuntimeError:
        try:
            candles = get(f"/historical/markets/{m['ticker']}/candlesticks", params).get("candlesticks", [])
        except RuntimeError:
            return None, "no_history"
    if not from_cache:
        store_candles(m["ticker"], params["start_ts"], params["end_ts"], candles)
    if not candles:
        return None, "no_history" if not from_cache else "never_qualified"
    vols, mids = [], []
    found = {}
    for i, c in enumerate(candles):
        vols.append(kb.num(c, "volume"))
        yb, ya = ohlc(c, "yes_bid"), ohlc(c, "yes_ask")
        mids.append((yb + ya) / 2 if yb and ya else None)
        when = dt.datetime.fromtimestamp(int(c["end_period_ts"]), dt.timezone.utc)
        if not yb or not ya or ya <= yb or ya - yb > kb.MAX_SPREAD:
            continue
        mid = (yb + ya) / 2
        if not (kb.YES_MIN <= mid <= kb.YES_MAX):
            continue
        band = next((f"{lo:g}-{hi:g}" for lo, hi in WIDE_BANDS if lo <= mid <= hi), None)
        if WIDE and (band is None or band in found):
            continue
        if sum(vols[-24:]) < kb.MIN_VOLUME_24H:
            continue
        hours_left = (end - when).total_seconds() / 3600
        days_left = (close - when).total_seconds() / 86400
        ok, _ = rules.allows(mtype, mid, hours_left, days_left)
        if not ok:
            continue
        no_bid, no_ask = 100 - ya, 100 - yb
        price = kb.order_price(m["ticker"], mid, no_bid, no_ask)   # same as the live engine
        fee = kb.fee_cents(1, price, fee_rate)
        if (100 - price - fee) / (price + fee) < kb.MIN_NET_RETURN:
            continue
        model = ""
        if mtype == "crypto" and models.crypto_currency(series):
            p = crypto_model_prob(m, series, when, hours_left)
            model = "none" if p is None else ("ok" if p * 100 <= mid - 3 else "veto")
        elif models.stock_symbols(series):
            p = stock_model_prob(m, series, when, hours_left)
            model = "none" if p is None else ("ok" if p * 100 <= mid - 3 else "veto")
        # what happened after we bought: for each stop level, the NO price we could have sold at
        stops, tps = {}, {}
        peak = mid
        fill_h = ""          # conservative fill check: a later YES bid reached our resting YES-ask
        our_yes_ask = 100 - price
        for c2 in candles[i + 1:]:
            b2, a2 = ohlc(c2, "yes_bid"), ohlc(c2, "yes_ask")
            if not b2 or not a2:
                continue
            peak = max(peak, (b2 + a2) / 2)
            hrs = (int(c2["end_period_ts"]) - int(c["end_period_ts"])) / 3600
            if fill_h == "" and hrs <= 24 and b2 >= our_yes_ask:
                fill_h = round(hrs, 1)
            for lvl in STOP_LEVELS:
                if lvl not in stops and b2 >= lvl:
                    stops[lvl] = max(0, 100 - a2)
            for lvl in TP_LEVELS:          # NO bid reached lvl: could sell and free the cash early
                if lvl not in tps and 100 - a2 >= lvl:
                    tps[lvl] = round((int(c2["end_period_ts"]) - int(c["end_period_ts"])) / 3600, 1)
        rec = {"ticker": m["ticker"], "event": m.get("event_ticker", ""), "series": series,
                "type": mtype, "entry": when.isoformat(timespec="minutes"), "yes_mid": mid,
                "no_price": price, "no_ask": no_ask, "fee": fee,
                "taker_fee": math.ceil(7 * no_ask * (100 - no_ask) / 10000), "model": model,
                "result": m.get("result"),
                # extra features for slicing
                "vol24": int(sum(vols[-24:])), "vol_total": int(sum(vols)),
                "mid_24h_ago": next((x for x in reversed(mids[:-24]) if x is not None), ""),
                "mid_first": next((x for x in mids if x is not None), ""),
                "hours_left": round(hours_left, 1), "days_left": round(days_left, 2),
                "life_frac": round(max(0.0, min(1.0, (when - kb.parse_ts(m.get("open_time") or m["close_time"]))
                                                .total_seconds() / max(1, (close - kb.parse_ts(m.get("open_time") or m["close_time"])).total_seconds()))), 3),
                "event_markets": "", "peak_yes": peak,
                **{f"stop{lvl}": stops.get(lvl, "") for lvl in STOP_LEVELS},
                **{f"tp{lvl}_h": tps.get(lvl, "") for lvl in TP_LEVELS}, "band": band or "",
                "fill_h": fill_h, "spread": ya - yb}
        # timeline around the entry: YES before (hours ago) and after (hours later), volume
        def back(h):
            j = len(mids) - 1 - h
            return mids[j] if 0 <= j < len(mids) and mids[j] is not None else ""
        later = []
        for c2 in candles[i + 1:i + 13]:
            b2, a2 = ohlc(c2, "yes_bid"), ohlc(c2, "yes_ask")
            later.append((b2 + a2) / 2 if b2 and a2 else None)
        def fwd(h):
            return later[h - 1] if len(later) >= h and later[h - 1] is not None else ""
        rec.update({f"mid_m{h}h": back(h) for h in (1, 3, 6, 12)})
        rec.update({f"mid_p{h}h": fwd(h) for h in (1, 3, 6, 12)})
        rec.update({"vol_1h": int(vols[-1] if vols else 0), "vol_6h": int(sum(vols[-6:])),
                    "vol_prev_6h": int(sum(vols[-12:-6]))})
        if TRADES:
            t0 = when.timestamp()
            rec.update(trade_fills(m["ticker"], t0, min(t0 + 24 * 3600, end.timestamp()), price, yb + 1))
        if not WIDE:
            return rec, "pick"
        found[band] = rec
    if WIDE and found:
        return list(found.values()), "pick"
    return None, "never_qualified"


# Maker fill models, always reported side by side (never one number alone). Calibrated on the live
# orders in data/order_outcomes.csv (Kalshi research, K-SANITY, 7 Dec 2026): the engine filled 88 of
# 489 orders, while "a trade went through our price" alone filled only 37 (all also filled live), and
# 51% of the orders touched without being traded through filled (51 of 99; 10 of 24 for tails, NO >= 90c).
# Orders placed 2 to 7 Dec 2026: estimates with wide error (about +-10 points), not constants.
# Assumes a touched order fills independently of the outcome (no extra adverse selection). Checked on the
# same orders (settled, touched only, not tails): filled 14 of 22 when NO won, 24 of 38 when NO lost.
# Tails: 4 of 4 settled, all NO won, too few to tell. Recheck as order_outcomes grows.
#   conservative: fills only if a trade goes through our price within the order's life (end of the queue)
#   calibrated:   through = 1; touched only = W_TOUCH (W_TOUCH_TAILS when NO >= 90c); else 0  (central)
#   optimistic:   every order fills at our price (upper bound)
# Needs the trade tape (BT_TRADES=1: f0_touch / f0_through); without it only optimistic and taker exist.
FILL_LIFE_H = kb.ORDER_LIFETIME_MIN / 60
W_TOUCH, W_TOUCH_TAILS = 0.51, 0.42
FILL_MODELS = ("conservative", "calibrated", "optimistic")


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def fill_weight(r, model):
    """Share of the order counted as filled under a fill model; None when the trade tape is missing."""
    if model == "optimistic":
        return 1.0
    if r.get("n_trades") in (None, ""):
        return None
    th, tc = _num(r.get("f0_through")), _num(r.get("f0_touch"))
    if th is not None and th <= FILL_LIFE_H:
        return 1.0
    if model == "calibrated" and tc is not None and tc <= FILL_LIFE_H:
        return W_TOUCH_TAILS if r["no_price"] >= 90 else W_TOUCH
    return 0.0


def maker_stats(rows, model):
    """ROI per $1, share filled and break-even extra cost (cents per filled contract) for one fill model."""
    ws = [fill_weight(r, model) for r in rows]
    if not rows or any(w is None for w in ws):
        return None
    filled = sum(ws)
    if filled <= 0:
        return dict(roi=None, fill=0.0, breakeven=None)
    stake = sum(w * (r["no_price"] + r["fee"]) for w, r in zip(ws, rows))
    pnl = sum(w * ((100 if r["result"] == "no" else 0) - r["no_price"] - r["fee"]) for w, r in zip(ws, rows))
    return dict(roi=pnl / stake, fill=filled / len(rows), breakeven=pnl / filled)


def _pct(x):
    return "n/a" if x is None else f"{x:+.1%}"


def summarize(picks, label):
    lines = [f"\n### {label}\n",
             "Maker profit per $1 staked under three fill models (calibrated is the central figure), "
             "and paying the ask. Break-even = extra cost per filled contract (cents) that takes the "
             "calibrated result to zero. Calibrated weights (touched only: 0.51, tails 0.42) come from the "
             "489 live orders of 2-7 Dec 2026 (99 touched only, 24 of them tails), about +-10 points of error; "
             "they assume a touched order fills regardless of the outcome.\n",
             "| type | picks | NO won | avg NO price | maker conservative | maker calibrated | maker optimistic | "
             "if paid the ask | filled (cons / cal) | break-even (cal) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    by = {}
    for b in picks:
        by.setdefault(b["type"], []).append(b)
    for t, rows in sorted(by.items()) + [("ALL", picks)]:
        if not rows:
            continue
        n = len(rows)
        wins = sum(r["result"] == "no" for r in rows)
        stake2 = sum(r["no_ask"] + r["taker_fee"] for r in rows)
        pnl2 = sum((100 if r["result"] == "no" else 0) - r["no_ask"] - r["taker_fee"] for r in rows)
        avg = sum(r["no_price"] for r in rows) / n
        s = {m: maker_stats(rows, m) for m in FILL_MODELS}
        roi = {m: (s[m] or {}).get("roi") for m in FILL_MODELS}
        fill = " / ".join("n/a" if s[m] is None else f"{s[m]['fill']:.0%}" for m in ("conservative", "calibrated"))
        be = (s["calibrated"] or {}).get("breakeven")
        lines.append(f"| {t} | {n} | {wins / n:.0%} | {avg:.0f}c | {_pct(roi['conservative'])} | {_pct(roi['calibrated'])} | "
                     f"{_pct(roi['optimistic'])} | {pnl2 / stake2:+.1%} | {fill} | {'n/a' if be is None else f'{be:+.1f}c'} |")
    return "\n".join(lines)


def main():
    global T0, T1
    load_cache()
    T1 = kb.now() - dt.timedelta(days=TO_DAYS)
    T0 = kb.now() - dt.timedelta(days=FROM_DAYS)
    params = {"status": "settled", "limit": 1000, "mve_filter": "only" if MVE else "exclude",
              "min_close_ts": int(T0.timestamp()), "max_close_ts": int(T1.timestamp())}
    stats, picks = {}, []
    markets, seen = [], set()

    def our_series():
        """Series the live rules can pick on, split across the parallel jobs."""
        allseries = get("/series", {}).get("series", [])
        keep = []
        for o in allseries:
            tk = o.get("ticker", "")
            cat = str(o.get("category") or "")
            SERIES[tk] = (cat, str(o.get("fee_type") or ""))
            mtype = rules.classify(tk, cat)
            if rules.TYPES.get(mtype) is None or ("maker" in SERIES[tk][1] and not MAKERFEE):
                continue
            if mtype == "sports" and tk not in edges.GAME_SERIES and not SPORTS_ALL:
                continue
            keep.append(tk)
        keep.sort()
        stats["series_total"] = len(allseries)
        stats["series_ours"] = len(keep)
        if PART != "":
            n = int(os.environ.get("BT_PARTS", "8"))
            keep = [x for x in keep
                    if int(hashlib.md5(x.encode()).hexdigest(), 16) % n == int(PART)]
        print(len(keep), "series in this job", flush=True)
        return keep

    def listing_all():
        allseries = get("/series", {}).get("series", [])
        for o in allseries:
            SERIES[o.get("ticker", "")] = (str(o.get("category") or ""), str(o.get("fee_type") or ""))
        n = int(os.environ.get("BT_PARTS", "8"))
        for m in paged("/markets", "markets", params, 3000000):
            ser = kb.series_of(m["ticker"])
            if PART != "" and int(hashlib.md5(ser.encode()).hexdigest(), 16) % n != int(PART):
                continue
            yield m

    def listing():
        if ALL:
            yield from listing_all()
            return
        # recent markets live under /markets, older ones were moved to /historical/markets
        for ser in our_series():
            for path, prm in (("/markets", {"series_ticker": ser, "status": "settled", "limit": 1000,
                                            "min_close_ts": params["min_close_ts"],
                                            "max_close_ts": params["max_close_ts"]}),
                              ("/historical/markets", {"series_ticker": ser, "limit": 1000})):
                n = 0
                if path == "/historical/markets":
                    hit = CACHE["lists"].get(ser)
                    if hit and time.time() - hit["t"] < HIST_LIST_MAX_AGE:
                        for m in hit["m"]:
                            if T0 <= kb.parse_ts(m["close_time"]) <= T1:
                                n += 1
                                yield dict(m, _arch=1)
                        stats["listed_from_cache"] = stats.get("listed_from_cache", 0) + n
                        continue
                    keep_m = []
                try:
                    for m in paged(path, "markets", prm, 200000):
                        try:
                            ct = kb.parse_ts(m["close_time"])
                        except (KeyError, ValueError):
                            continue
                        if path == "/historical/markets" and kb.num(m, "volume") >= kb.MIN_VOLUME_24H \
                                and m.get("result") in ("yes", "no"):
                            keep_m.append({k2: m.get(k2) for k2 in (
                                "ticker", "event_ticker", "result", "volume", "volume_fp", "open_time",
                                "close_time", "expected_expiration_time", "expiration_time",
                                "strike_type", "floor_strike", "cap_strike")})
                        if T0 <= ct <= T1:
                            n += 1
                            yield dict(m, _arch=1) if path == "/historical/markets" else m
                    if path == "/historical/markets":
                        CACHE["lists"][ser] = {"t": time.time(), "m": keep_m}
                except RuntimeError as e:
                    print(ser, path, "failed:", str(e)[:120], flush=True)
                stats["listed" + path.replace("/", "_")] = stats.get("listed" + path.replace("/", "_"), 0) + n

    for m in listing():
        t = m["ticker"]
        if t in seen:
            continue
        seen.add(t)
        if (t.startswith("KXMVE") and not MVE) or m.get("result") not in ("yes", "no"):
            continue
        if kb.num(m, "volume") < kb.MIN_VOLUME_24H:
            stats["low_volume"] = stats.get("low_volume", 0) + 1
            continue
        markets.append(m)
    stats["settled_markets"] = len(markets)
    # classify first (cheap), drop markets that could never qualify, then sample sports
    todo = []
    for m in markets:
        series = kb.series_of(m["ticker"])
        cat, fee_type = series_info(series)
        mtype = rules.classify(series, cat)
        if ALL and rules.TYPES.get(mtype) is None:
            rules.TYPES[mtype] = dict(DEFAULT_RULE)    # test what the live engine skips
        if LONG and mtype in LONG_TYPES and rules.TYPES.get(mtype):
            rules.TYPES[mtype] = dict(rules.TYPES[mtype], max_days=60)
        rule = rules.TYPES.get(mtype)
        if rule is None:
            stats["type_" + mtype] = stats.get("type_" + mtype, 0) + 1
            continue
        if "maker" in fee_type and not MAKERFEE:
            stats["maker_fee_series"] = stats.get("maker_fee_series", 0) + 1
            continue
        try:
            life_h = (kb.parse_ts(m["close_time"]) - kb.parse_ts(m["open_time"])).total_seconds() / 3600
        except (KeyError, ValueError):
            life_h = 999
        if life_h <= rule["cutoff_h"]:
            stats["too_short_lived"] = stats.get("too_short_lived", 0) + 1   # e.g. hourly crypto
            continue
        if mtype == "sports" and series not in edges.GAME_SERIES and not ALL and not SPORTS_ALL:
            stats["sports_no_odds_check"] = stats.get("sports_no_odds_check", 0) + 1  # live engine skips these
            continue
        todo.append((m, mtype, series))
    random.seed(7)
    if ALL:                                       # even coverage: cap each Kapp category
        bycat = {}
        for x in todo:
            bycat.setdefault(SERIES.get(x[2], ("",))[0] or "?", []).append(x)
        todo = []
        for c, xs in bycat.items():
            todo += random.sample(xs, min(len(xs), PER_CAT // max(1, int(os.environ.get("BT_PARTS", "8")))))
    sports = [x for x in todo if x[1] == "sports"]
    rest = [x for x in todo if x[1] != "sports"]
    if len(sports) > MAX_SPORTS:
        stats["sports_sampled_out"] = len(sports) - MAX_SPORTS
        sports = random.sample(sports, MAX_SPORTS)
    todo = (rest + sports)[:MAX_MARKETS]
    stats["replayed"] = len(todo)
    print("replaying", len(todo), "markets", flush=True)

    groups = list(batches([x for x in todo if x[0]["ticker"] not in CACHE["candles"]
                           and not x[0].get("_arch")]))
    print("fetching", len(groups), "batches", flush=True)
    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(fetch_batch, groups))
    stats["batched"] = len(BATCH)
    print("batched", len(BATCH), "of", len(todo), flush=True)

    def work(x):
        if MAX_MINUTES and time.time() - STARTED > MAX_MINUTES * 60:
            return None, "out_of_time"           # save what we have instead of losing it
        try:
            maker = "maker" in SERIES.get(x[2], ("", ""))[1]
            return replay(x[0], x[1], x[2], kb.MAKER_FEE_RATE if maker else 0.0)
        except Exception as e:                   # one odd market must not kill the slice
            print("replay error", x[0].get("ticker"), str(e)[:120], flush=True)
            return None, "replay_error"

    with ThreadPoolExecutor(THREADS) as pool:
        for i, (pick, why) in enumerate(pool.map(work, todo), 1):
            stats[why] = stats.get(why, 0) + 1
            for b in (pick if isinstance(pick, list) else [pick] if pick else []):
                b["cat"] = SERIES.get(b["series"], ("",))[0]
                picks.append(b)
            if i % 2000 == 0:
                save_cache()                     # keep progress even if the job is cut off
            if i % 1000 == 0:
                print(i, "replayed,", len(picks), "picks,", CALLS["n"], "calls", flush=True)

    save_cache()
    stats["cache_markets"] = len(CACHE["candles"])
    os.makedirs(OUT, exist_ok=True)
    tag = PART or "all"
    with open(os.path.join(OUT, f"bt_part_{tag}.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(picks)
    with open(os.path.join(OUT, f"bt_part_{tag}.json"), "w") as f:
        json.dump(stats, f)
    print(json.dumps(stats, indent=1))
    if not PART:
        combine([os.path.join(OUT, "bt_part_all.csv")])


# Columns that measure what happened AFTER the entry (outcome data, never a filter or a model input,
# or the test looks into the future): vol_total, peak_yes, stop*, tp*_h, fill_h, n_trades,
# f*_touch, f*_through, fy_touch, mid_p*h. Everything else is known at the entry (pre_*, mid_m*h,
# vol_1h/6h/prev_6h are from before it). result is the settlement.
FUTURE_FIELDS = ("vol_total", "peak_yes", "fill_h", "n_trades", "fy_touch")
FUTURE_PREFIXES = ("stop", "tp", "f0_", "f1_", "f2_", "mid_p")


def is_future_field(name):
    """True for a backtest_picks column that is only known after the entry."""
    return name in FUTURE_FIELDS or name.startswith(FUTURE_PREFIXES)


FIELDS = ["ticker", "event", "series", "type", "entry", "yes_mid", "no_price", "no_ask", "fee",
          "days_left",
          "taker_fee", "model", "result", "cat", "vol24", "vol_total", "mid_24h_ago", "mid_first",
          "hours_left", "life_frac", "event_markets", "peak_yes"] + [f"stop{l}" for l in (15, 20, 25, 30, 40, 50, 60)] \
         + [f"tp{l}_h" for l in (97, 98, 99)] + ["band", "fill_h", "spread", "n_trades"] + [f"f{d}_{k}" for d in (0, 1, 2) for k in ("touch", "through")] \
         + [f"pre_{a}_{h}h" for h in (1, 6) for a in ("yes", "no", "yes_trades", "big_yes")] \
         + [f"mid_m{h}h" for h in (1, 3, 6, 12)] + [f"mid_p{h}h" for h in (1, 3, 6, 12)] \
         + ["vol_1h", "vol_6h", "vol_prev_6h", "fy_touch", "yes_bid_c"]
STOP_LEVELS = (15, 20, 25, 30, 40, 50, 60)


def tape(ticker, a, b):
    """Real trades in [a, b] as compact rows [ts, yes price c, count, 1 if YES taker], cached
    so reruns of the same rules skip the slowest part of the trade tape test."""
    hit = CACHE["trades"].get(ticker)
    if hit and hit["w"][0] <= a and hit["w"][1] >= b:
        return [r for r in hit["t"] if a <= r[0] <= b]
    rows = []
    for path in ("/markets/trades", "/historical/trades"):
        try:
            got = list(paged(path, "trades", {"ticker": ticker, "min_ts": int(a), "max_ts": int(b),
                                               "limit": 1000}, 20000))
        except RuntimeError:
            got = []
        if got:
            for t in got:
                yp = t.get("yes_price_dollars")
                yp = float(yp) * 100 if yp not in (None, "") else float(t.get("yes_price") or 0)
                side = t.get("taker_outcome_side") or t.get("taker_side")
                rows.append([int(kb.parse_ts(t["created_time"]).timestamp()), yp,
                             float(t.get("count_fp") or t.get("count") or 0), 1 if side == "yes" else 0])
            break
    rows.sort()
    with CACHE_LOCK:
        CACHE["trades"][ticker] = {"w": [int(a), int(b)], "t": rows}
    return rows


def trade_fills(ticker, t0, t1, price, yes_bid=None):
    """Hours until a resting NO at price, price-1, price-2 would have filled, from real trades.
    touch: a YES taker paid at least our YES ask. through: paid more (we were surely ahead in line).
    Also who was trading in the 6 hours BEFORE we pick."""
    rows = tape(ticker, t0 - 6 * 3600, t1)
    after = [r for r in rows if r[0] >= t0]
    out = {}
    for d in (0, 1, 2):
        ask = 100 - (price - d)
        for kind in ("touch", "through"):
            out[f"f{d}_{kind}"] = ""
            for ts, yp, q, yes in after:
                if yes and ((yp >= ask - 1e-6) if kind == "touch" else (yp > ask + 1e-6)):
                    out[f"f{d}_{kind}"] = round((ts - t0) / 3600, 2)
                    break
    out["n_trades"] = len(after)
    # the other side: a resting YES bid at yes_bid fills when a NO taker sells YES at or under it
    out["fy_touch"] = ""
    if yes_bid:
        for ts, yp, q, yes in after:
            if not yes and yp <= yes_bid + 1e-6:
                out["fy_touch"] = round((ts - t0) / 3600, 2)
                break
    out["yes_bid_c"] = yes_bid or ""
    for hrs in (1, 6):
        win = [r for r in rows if t0 - hrs * 3600 <= r[0] < t0]
        ys = [r[2] for r in win if r[3]]
        out[f"pre_yes_{hrs}h"] = int(sum(ys))
        out[f"pre_no_{hrs}h"] = int(sum(r[2] for r in win if not r[3]))
        out[f"pre_yes_trades_{hrs}h"], out[f"pre_big_yes_{hrs}h"] = len(ys), int(max(ys or [0]))
    return out


def live_rule(b):
    """Would today's live engine have taken it, as far as history can tell?"""
    if b["type"] == "financial" and b["model"] == "veto":
        return False                      # stock model still gates; crypto model was dropped
    return True


def combine(paths, title=None):
    picks, stats = [], {}
    want = int(os.environ.get("BT_PARTS") or 0)
    if want and len(paths) < want:                   # a slice crashed: don't publish a partial test as whole
        sys.exit(f"only {len(paths)} of {want} backtest parts arrived; results not saved")
    for p in paths:
        with open(p) as f:
            picks += list(csv.DictReader(f))
        j = p[:-4] + ".json"
        if os.path.exists(j):
            for k2, v in json.load(open(j)).items():
                stats[k2] = stats.get(k2, 0) + v
    for b in picks:
        for k2 in ("no_price", "no_ask", "fee", "taker_fee"):
            b[k2] = int(b[k2])
    picks.sort(key=lambda b: b["entry"])
    kept, seen_events = [], set()
    for b in picks:                        # one pick per event / game, earliest entry (all kept in wide mode)
        if WIDE:
            kept.append(b)
            continue
        key = kb.game_key(b["ticker"], b["event"])
        if b["event"] in seen_events or key in seen_events:
            continue
        seen_events.update({b["event"], key})
        kept.append(b)
    live = [b for b in kept if live_rule(b)]
    suffix = (f"_oos{TO_DAYS}" if TO_DAYS else "") + ("_trades" if TRADES else "") + (f"_spread{kb.MAX_SPREAD}" if os.environ.get("BT_MAX_SPREAD") else "") + ("_makerfee" if MAKERFEE else "") + ("_wide" if WIDE else "") + ("_all" if ALL else "") + ("_long" if LONG else "") + ("_mve" if MVE else "") + ("_rules" if RULES_OVERRIDE else "")
    with open(os.path.join(OUT, f"backtest_picks{suffix}.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS + ["live"])
        w.writeheader()
        for b in kept:
            w.writerow(dict(b, live=live_rule(b)))
    months = {}
    for b in live:
        months.setdefault(b["entry"][:7], []).append(b)
    month_lines = ["\n### Month by month (live rules)\n",
                   "| month | picks | NO won | maker conservative | maker calibrated | maker optimistic | if paid the ask |",
                   "|---|---|---|---|---|---|---|"]
    for mo in sorted(months):
        r = months[mo]
        st2 = sum(x["no_ask"] + x["taker_fee"] for x in r)
        pl2 = sum((100 if x["result"] == "no" else 0) - x["no_ask"] - x["taker_fee"] for x in r)
        wins = sum(x["result"] == "no" for x in r)
        roi = [_pct((maker_stats(r, m) or {}).get("roi")) for m in FILL_MODELS]
        month_lines.append(f"| {mo} | {len(r)} | {wins / len(r):.0%} | {' | '.join(roi)} | {pl2 / st2:+.1%} |")
    crypto = [b for b in kept if b["type"] == "crypto"]
    md = [title or f"# Backtest (run {kb.now():%Y-%m-%d %H:%M} UTC)\n",
          "Maker results under three fill models: conservative (a trade went through our price within "
          f"{kb.ORDER_LIFETIME_MIN} min), calibrated on live orders (central figure) and optimistic (every "
          "order fills, an upper bound), plus paying the ask. Conservative and calibrated need the trade "
          "tape (trades=1). Weather and sports show the plain rule; the live engine adds forecast and "
          "sharp odds checks on top.\n",
          f"Coverage: {len(paths)} part(s); markets not replayed because a slice ran out of time: "
          f"{stats.get('out_of_time', 0)}, replay errors: {stats.get('replay_error', 0)}.\n",
          run_id_line(len(kept), len(live)),
          summarize(live, "What today's rules would have pick"),
          "\n".join(month_lines),
          summarize([b for b in crypto if b["model"] == "veto"], "Crypto picks the model blocked"),
          summarize([b for b in kept if b["type"] == "financial" and b["model"] == "veto"], "Stock picks the model blocked"),
          "\n### Filter counts\n", "```", json.dumps(stats, indent=1), "```"]
    with open(os.path.join(OUT, f"backtest{suffix}.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "combine":
        import glob
        combine(sorted(glob.glob(os.path.join(sys.argv[2], "*.csv"))),
                title=f"# Backtest, last {DAYS} days (run {kb.now():%Y-%m-%d %H:%M} UTC)\n")
    else:
        main()
