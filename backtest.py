"""Replay the bot's rules on Kalshi's settled markets from the last BT_DAYS days.

Public data only, no keys. For each settled market it walks the hourly price history,
finds the first hour our rules would have bought NO, and scores it against the result.
Writes data/backtest.md and data/backtest_bets.csv.

What it can and can't replay:
  * price band, spread, 24h volume, per type timing, fee series skip, one bet per event: yes
  * crypto price model: yes (Deribit history)
  * weather forecast veto, sports sharp odds check, Polymarket veto, gas model: no
    (no free history), so those types show the plain longshot rule only.
"""
import csv, datetime as dt, json, math, os, sys, time
import requests

import kalshi_bot as kb
import models, rules

BASE = "https://api.elections.kalshi.com/trade-api/v2"
DAYS = int(os.environ.get("BT_DAYS", "30"))
MAX_MARKETS = int(os.environ.get("BT_MAX_MARKETS", "6000"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
S = requests.Session()
CALLS = {"n": 0}


def get(path, params=None, base=BASE):
    for attempt in range(5):
        CALLS["n"] += 1
        r = S.get(base + path, params=params, timeout=30)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(1.5 * 2 ** attempt)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{path} -> {r.status_code} {r.text[:200]}")
        time.sleep(0.06)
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
    spot, vol = crypto_hist(cur, T0 - dt.timedelta(days=DAYS + 9), T1)
    h = int(when.timestamp()) // 3600
    sp = next((spot[h - i] for i in range(4) if h - i in spot), None)
    vv = next((vol[h - i] for i in range(4) if h - i in vol), None)
    if sp is None or vv is None:
        return None
    fake = lambda url, params: ({"result": {"index_price": sp}} if "index_price" in url
                                else {"result": {"data": [[0, 0, 0, 0, vv]]}})
    return models.crypto_prob(m, series, hours_left, {}, get=fake)


# ---- replay one market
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
    try:
        candles = get(f"/series/{series}/markets/{m['ticker']}/candlesticks", params).get("candlesticks", [])
    except RuntimeError:
        try:
            candles = get(f"/historical/markets/{m['ticker']}/candlesticks", params).get("candlesticks", [])
        except RuntimeError:
            return None, "no_history"
    if not candles:
        return None, "no_history"
    vols = []
    for i, c in enumerate(candles):
        vols.append(kb.num(c, "volume"))
        yb, ya = ohlc(c, "yes_bid"), ohlc(c, "yes_ask")
        when = dt.datetime.fromtimestamp(int(c["end_period_ts"]), dt.timezone.utc)
        if not yb or not ya or ya <= yb or ya - yb > kb.MAX_SPREAD:
            continue
        mid = (yb + ya) / 2
        if not (kb.YES_MIN <= mid <= kb.YES_MAX):
            continue
        if sum(vols[-24:]) < kb.MIN_VOLUME_24H:
            continue
        hours_left = (end - when).total_seconds() / 3600
        days_left = (close - when).total_seconds() / 86400
        ok, _ = rules.allows(mtype, mid, hours_left, days_left)
        if not ok:
            continue
        no_bid, no_ask = 100 - ya, 100 - yb
        price = no_bid + 1 if no_bid + 1 < no_ask else no_bid
        fee = kb.fee_cents(1, price, fee_rate)
        if (100 - price - fee) / (price + fee) < kb.MIN_NET_RETURN:
            continue
        model = ""
        if mtype == "crypto" and models.crypto_currency(series):
            p = crypto_model_prob(m, series, when, hours_left)
            model = "none" if p is None else ("ok" if p * 100 <= mid - 3 else "veto")
        return {"ticker": m["ticker"], "event": m.get("event_ticker", ""), "series": series,
                "type": mtype, "entry": when.isoformat(timespec="minutes"), "yes_mid": mid,
                "no_price": price, "no_ask": no_ask, "fee": fee,
                "taker_fee": math.ceil(7 * no_ask * (100 - no_ask) / 10000), "model": model,
                "result": m.get("result")}, "bet"
    return None, "never_qualified"


def summarize(bets, label):
    lines = [f"\n### {label}\n", "| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |",
             "|---|---|---|---|---|---|"]
    by = {}
    for b in bets:
        by.setdefault(b["type"], []).append(b)
    tot = []
    for t, rows in sorted(by.items()) + [("ALL", bets)]:
        if not rows:
            continue
        n = len(rows)
        wins = sum(r["result"] == "no" for r in rows)
        stake = sum(r["no_price"] + r["fee"] for r in rows)
        pnl = sum((100 if r["result"] == "no" else 0) - r["no_price"] - r["fee"] for r in rows)
        stake2 = sum(r["no_ask"] + r["taker_fee"] for r in rows)
        pnl2 = sum((100 if r["result"] == "no" else 0) - r["no_ask"] - r["taker_fee"] for r in rows)
        avg = sum(r["no_price"] for r in rows) / n
        lines.append(f"| {t} | {n} | {wins / n:.0%} | {avg:.0f}c | {pnl / stake:+.1%} | {pnl2 / stake2:+.1%} |")
    return "\n".join(lines)


def main():
    global T0, T1
    T1 = kb.now()
    T0 = T1 - dt.timedelta(days=DAYS)
    params = {"status": "settled", "limit": 1000, "mve_filter": "exclude",
              "min_close_ts": int(T0.timestamp()), "max_close_ts": int(T1.timestamp())}
    stats, bets, seen_events = {}, [], set()
    markets = []
    for m in paged("/markets", "markets", params, 200000):
        t = m["ticker"]
        if t.startswith("KXMVE") or m.get("result") not in ("yes", "no"):
            continue
        if kb.num(m, "volume") < kb.MIN_VOLUME_24H:
            stats["low_volume"] = stats.get("low_volume", 0) + 1
            continue
        markets.append(m)
    stats["settled_markets"] = len(markets)
    print("markets to replay:", len(markets), flush=True)
    markets.sort(key=lambda m: m["close_time"])
    done = 0
    for m in markets:
        if done >= MAX_MARKETS:
            stats["capped"] = stats.get("capped", 0) + 1
            continue
        series = kb.series_of(m["ticker"])
        cat, fee_type = series_info(series)
        mtype = rules.classify(series, cat)
        if rules.TYPES.get(mtype) is None:
            stats["type_" + mtype] = stats.get("type_" + mtype, 0) + 1
            continue
        if "maker" in fee_type:
            stats["maker_fee_series"] = stats.get("maker_fee_series", 0) + 1
            continue
        done += 1
        bet, why = replay(m, mtype, series, 0.0)
        stats[why] = stats.get(why, 0) + 1
        if bet:
            bets.append(bet)
        if done % 250 == 0:
            print(done, "replayed,", len(bets), "bets,", CALLS["n"], "calls", flush=True)

    # one bet per event, earliest entry (the bot never doubles up on an event)
    bets.sort(key=lambda b: b["entry"])
    kept = []
    for b in bets:
        key = kb.game_key(b["ticker"], b["event"]) if hasattr(kb, "game_key") else b["event"]
        if b["event"] in seen_events or key in seen_events:
            continue
        seen_events.update({b["event"], key})
        kept.append(b)

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "backtest_bets.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(kept[0].keys()) if kept else ["ticker"])
        w.writeheader()
        w.writerows(kept)
    crypto = [b for b in kept if b["type"] == "crypto"]
    md = [f"# Backtest, last {DAYS} days (run {T1:%Y-%m-%d %H:%M} UTC)\n",
          "Assumes every resting NO order filled at our price (optimistic) and also shows "
          "paying the ask (pessimistic). Weather, sports, gas show the plain longshot rule; "
          "the live bot adds forecast, sharp odds and model checks on top.\n",
          summarize(kept, "Every bet the rules would have placed"),
          summarize([b for b in crypto if b["model"] == "ok"], "Crypto with the Deribit model (what the bot does now)"),
          summarize([b for b in crypto if b["model"] == "veto"], "Crypto bets the model would have blocked"),
          "\n### Filter counts\n", "```", json.dumps(stats, indent=1), "```"]
    with open(os.path.join(OUT, "backtest.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
