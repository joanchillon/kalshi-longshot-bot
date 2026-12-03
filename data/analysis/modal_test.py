"""Weather middle brackets by position on the ladder: is our bracket the market's favorite
(highest priced bracket in the event at the moment we pick), next to it, or further away?
Also: does the crowd's favorite bracket sit above or below the one that really happened.
Writes data/selfcheck.md (only as a carrier; the next self check overwrites it)."""
import csv, datetime as dt, os, random, re, time, collections
from concurrent.futures import ThreadPoolExecutor
import requests

import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.dirname(_o.path.dirname(_o.path.abspath(__file__))))); import endpoints
B = endpoints.EXTERNAL + "/trade-api/v2"
S = requests.Session()
DATA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get(path, params=None):
    for i in range(8):
        try:
            r = S.get(B + path, params=params, timeout=30)
        except Exception:
            time.sleep(1 + i); continue
        if r.status_code == 429:
            time.sleep(1 + i); continue
        return r.json() if r.status_code == 200 else {}
    return {}


rows = []
for f, lo, hi in (("backtest_picks_trades_spread3_rules.csv", 30, 70), ("backtest_picks_trades_spread4_rules.csv", 70.01, 80)):
    for x in csv.DictReader(open(os.path.join(DATA, f))):
        if (x["type"] == "weather" and x["series"].startswith("KXHIGH") and x["f0_through"] != ""
                and lo <= float(x["yes_mid"]) <= hi and float(x["spread"] or 0) <= 3
                and float(x["hours_left"] or 0) >= 6 and "-B" in x["ticker"]):
            rows.append(x)
random.seed(1)
rows = random.sample(rows, min(1800, len(rows)))
print(len(rows), "middle bracket picks sampled")


def lo_of(t):
    m = re.search(r"-B(\d+(?:\.\d+)?)$", t)
    return float(m.group(1)) if m else None


def ladder(x):
    ev = x["ticker"].rsplit("-", 1)[0]
    ms = get("/markets", {"event_ticker": ev, "limit": 100}).get("markets") or \
        get("/historical/markets", {"event_ticker": ev, "limit": 100}).get("markets") or []
    e = int(dt.datetime.fromisoformat(x["entry"].replace("Z", "+00:00")).timestamp())
    prices = {}
    for m in ms:
        t = m["ticker"]
        if "-B" not in t:
            continue
        s = t.split("-")[0]
        p = {"start_ts": e - 3 * 3600, "end_ts": e, "period_interval": 60}
        cs = get(f"/series/{s}/markets/{t}/candlesticks", p).get("candlesticks") or \
            get(f"/historical/markets/{t}/candlesticks", p).get("candlesticks") or []
        for c in reversed(cs):
            a, b = c.get("yes_ask") or {}, c.get("yes_bid") or {}
            va, vb = a.get("close_dollars") or a.get("close"), b.get("close_dollars") or b.get("close")
            if va not in (None, "") and vb not in (None, ""):
                va, vb = float(va), float(vb)
                va, vb = (va / 100 if va > 1.5 else va), (vb / 100 if vb > 1.5 else vb)
                prices[t] = (va + vb) / 2
                break
    if x["ticker"] not in prices or len(prices) < 3:
        return None
    fav = max(prices, key=prices.get)
    order = sorted(prices, key=lo_of)
    pos = order.index(x["ticker"]) - order.index(fav)
    winner = next((m["ticker"] for m in ms if m.get("result") == "yes" and "-B" in m["ticker"]), None)
    wpos = (order.index(winner) - order.index(fav)) if winner in order else None
    return x, pos, wpos, prices[fav]


with ThreadPoolExecutor(6) as ex:
    got = [g for g in ex.map(ladder, rows) if g]


def roi(b):
    c = sum(float(x["no_price"]) + float(x["fee"]) for x in b)
    return f"{(sum(100 for x in b if x['result'] == 'no') - c) / c:+.1%} ({len(b)})" if c else "-"


lines = ["# Weather middle brackets by position on the ladder (last year, cautious fills)", "",
         "Position 0 = the bracket the market priced highest when we pick; +1 = one bracket warmer, -1 = cooler.", "",
         "| Our bracket | Profit per $1 (picks) |", "|---|---|"]
by = collections.defaultdict(list)
for x, pos, w, fp in got:
    by[max(-2, min(2, pos))].append(x)
for k in sorted(by):
    lines.append(f"| {'+' if k > 0 else ''}{k}{' or more' if abs(k) == 2 else ''} | {roi(by[k])} |")
w = collections.Counter(max(-2, min(2, w)) for _, _, w, _ in got if w is not None)
n = sum(w.values())
lines += ["", "Where the real high landed vs the market's favorite bracket:", "",
          "| Landed | Share |", "|---|---|"] + [f"| {k:+d} | {v / n:.0%} |" for k, v in sorted(w.items())]
fp = [f for _, _, _, f in got]
lines += ["", f"Average price of the favorite bracket: {sum(fp) / len(fp):.0%}; it actually won "
          f"{w.get(0, 0) / n:.0%} of the time."]
open(os.path.join(DATA, "selfcheck.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
