"""Stage 2: hourly candles for each listed market -> bid/ask/last and volume at fixed lead times
before the market's end (earlier of close and expected expiration)."""
import json, sys, time, threading, datetime as dt, requests, collections
from concurrent.futures import ThreadPoolExecutor
B = "https://api.elections.kalshi.com/trade-api/v2"
LEADS = (1, 3, 6, 12, 24, 48, 72, 168)
S = threading.local()
def sess():
    if not hasattr(S, "s"): S.s = requests.Session()
    return S.s
def get(path, params):
    for a in range(7):
        try:
            r = sess().get(B + path, params=params, timeout=60)
        except requests.RequestException:
            time.sleep(2 ** a); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(1.5 * 2 ** a); continue
        if r.status_code >= 400:
            return None
        return r.json()
    return None
def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
def c(v):
    if not isinstance(v, dict): return None
    for k in ("close_dollars", "close"):
        x = v.get(k)
        if x not in (None, ""):
            x = float(x); return x * 100 if k.endswith("dollars") else x
    return None
def vol(cd):
    for k in ("volume_fp", "volume"):
        if cd.get(k) in (None, ""): continue
        try: return float(cd[k])
        except (TypeError, ValueError): pass
    return 0.0
def oi(cd):
    for k in ("open_interest_fp", "open_interest"):
        if cd.get(k) in (None, ""): continue
        try: return float(cd[k])
        except (TypeError, ValueError): pass
    return None
def features(m, cs):
    # Scheduled end, not the actual close: a market that closes early because its event happened
    # would otherwise tell us the outcome through the timing. Snapshots after the actual close are
    # dropped (the market could no longer be traded then).
    close = ts(m["close_time"])
    end = close
    if m.get("expected_expiration_time"):
        try: end = ts(m["expected_expiration_time"])
        except ValueError: pass
    cs = sorted(cs, key=lambda x: int(x["end_period_ts"]))
    times = [int(x["end_period_ts"]) for x in cs]
    cum, run = [], 0.0
    for x in cs:
        run += vol(x); cum.append(run)
    out = {"end_ts": end, "close_ts": close}
    import bisect
    for L in LEADS:
        if end - L * 3600 >= close: continue      # already closed at that time
        i = bisect.bisect_right(times, end - L * 3600) - 1
        if i < 0: continue
        x = cs[i]
        j = bisect.bisect_right(times, end - L * 3600 - 86400) - 1
        out[f"b{L}"], out[f"a{L}"], out[f"p{L}"] = c(x.get("yes_bid")), c(x.get("yes_ask")), c(x.get("price"))
        out[f"v{L}"] = round(cum[i] - (cum[j] if j >= 0 else 0), 1)
        out[f"cv{L}"] = round(cum[i], 1)            # traded in the 8 day window up to this point
        out[f"oi{L}"] = oi(x)
        out[f"age{L}"] = round((end - L * 3600 - times[i]) / 3600, 1)   # hours since that candle
    return out
ms = [json.loads(l) for l in open("/home/claude/mkt/markets.jsonl.sample")]
seen = set(); uniq = []
for m in ms:
    if m["ticker"] not in seen: seen.add(m["ticker"]); uniq.append(m)
ms = uniq
done = set()
try:
    for l in open("/home/claude/mkt/features3.jsonl"): done.add(json.loads(l)["ticker"])
except FileNotFoundError: pass
ms = [m for m in ms if m["ticker"] not in done]
print(len(ms), "markets to fetch", flush=True)
out = open("/home/claude/mkt/features3.jsonl", "a"); lock = threading.Lock(); n = {"ok": 0, "miss": 0}
def write(m, cs):
    with lock:
        if cs:
            r = dict(m); r.update(features(m, cs)); out.write(json.dumps(r) + "\n"); n["ok"] += 1
        else: n["miss"] += 1
        if (n["ok"] + n["miss"]) % 2000 == 0: print(n, flush=True); out.flush()
def live_group(g):
    ends = [max(ts(m["close_time"]), ts(m["expected_expiration_time"]) if m.get("expected_expiration_time") else 0) for m in g]
    p = {"market_tickers": ",".join(m["ticker"] for m in g), "start_ts": int(min(ends) - 8 * 86400),
         "end_ts": int(max(ends) + 3600), "period_interval": 60}
    d = get("/markets/candlesticks", p)
    got = {}
    for row in (d or {}).get("markets", []) or []:
        got[row.get("market_ticker") or row.get("ticker")] = row.get("candlesticks") or []
    for m in g:
        cs = got.get(m["ticker"])
        if cs is None:
            arch_one(m); continue
        write(m, cs)
def arch_one(m):
    e = ts(m["close_time"])
    x = ts(m["expected_expiration_time"]) if m.get("expected_expiration_time") else e
    p = {"start_ts": int(min(e, x) - 8 * 86400), "end_ts": int(e + 3600), "period_interval": 60}
    d = get(f"/historical/markets/{m['ticker']}/candlesticks", p)
    if d is None:
        d = get(f"/series/{m['series']}/markets/{m['ticker']}/candlesticks", p)
    write(m, (d or {}).get("candlesticks") or [])
live = sorted([m for m in ms if not m["arch"]], key=lambda m: m["close_time"])
groups, cur = [], []
for m in live:
    if cur and (len(cur) >= 50 or ts(m["close_time"]) - ts(cur[0]["close_time"]) > 2 * 86400):
        groups.append(cur); cur = []
    cur.append(m)
if cur: groups.append(cur)
arch = [m for m in ms if m["arch"]]
with ThreadPoolExecutor(12) as ex:
    list(ex.map(live_group, groups))
    list(ex.map(arch_one, arch))
out.close(); print("done", n, flush=True)
