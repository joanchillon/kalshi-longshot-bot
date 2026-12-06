import json, time, threading, requests, bisect
from concurrent.futures import ThreadPoolExecutor
B = "https://api.elections.kalshi.com/trade-api/v2"
S = threading.local()
def get(path, params):
    if not hasattr(S, "s"): S.s = requests.Session()
    for a in range(7):
        try: r = S.s.get(B + path, params=params, timeout=60)
        except requests.RequestException: time.sleep(2 ** a); continue
        if r.status_code == 429 or r.status_code >= 500: time.sleep(1.5 * 2 ** a); continue
        return r.json() if r.status_code < 400 else None
    return None
def cents(v):
    if not isinstance(v, dict): return None
    for k in ("close_dollars", "close"):
        if v.get(k) not in (None, ""): return round(float(v[k]) * 100, 2)
    return None
rows = json.load(open("/home/claude/mkt/soccer_matched.json"))
def one(o):
    p = {"start_ts": int(o["ko"] - 3 * 86400), "end_ts": int(o["ko"] + 3600), "period_interval": 60}
    d = get(f"/historical/markets/{o['ticker']}/candlesticks", p) if o["arch"] else None
    if not d or not d.get("candlesticks"):
        d = get(f"/series/{o['series']}/markets/{o['ticker']}/candlesticks", p) or d
    cs = sorted((d or {}).get("candlesticks") or [], key=lambda c: int(c["end_period_ts"]))
    ts = [int(c["end_period_ts"]) for c in cs]
    for lab, lead in (("k1", 3600), ("k3", 3 * 3600), ("k24", 24 * 3600)):
        i = bisect.bisect_right(ts, o["ko"] - lead) - 1
        if i >= 0 and o["ko"] - lead - ts[i] <= 3 * 3600:
            o[lab + "b"], o[lab + "a"] = cents(cs[i].get("yes_bid")), cents(cs[i].get("yes_ask"))
    return o
with ThreadPoolExecutor(10) as ex: rows = list(ex.map(one, rows))
json.dump(rows, open("/home/claude/mkt/soccer_priced.json", "w"))
print(sum(1 for o in rows if o.get("k1a") is not None), len(rows))
