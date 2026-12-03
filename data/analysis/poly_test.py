"""Do weather model forecasts tell us which middle brackets to pick against?

For every weather middle pick in the backtests (last year and the year before), fetch the model
forecast of that day's high that existed one and two days earlier (Open-Meteo previous runs
archive, free) and compare it with the bracket:
  * profit by distance between the bracket and the forecast high
  * a model chance for the bracket (normal around the forecast, spread fitted on the first half)
    and profit by how much the market's YES price is above that chance
Writes data/forecast_test.md. Run on GitHub (Open-Meteo is not reachable from the sandbox)."""
import csv, datetime as dt, math, os, re, sys, time, collections
import requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import edges

D = "data/"
LY = ["backtest_picks_trades_rules.csv", "backtest_picks_trades_spread3_rules.csv", "backtest_picks_trades_spread4_rules.csv",
      "backtest_picks_trades_spread5_rules.csv"]
PY = ["backtest_picks_oos365_trades.csv", "backtest_picks_oos365_trades_spread3_rules.csv",
      "backtest_picks_oos365_trades_spread4_rules.csv", "backtest_picks_oos365_trades_spread5_rules.csv",
      "backtest_picks_oos365_trades_spread8_rules.csv"]
ALLF = sorted(f for f in os.listdir(D) if f.startswith("backtest_picks") and f.endswith(".csv"))


def strikes():
    """B bracket centers per event, from every backtest file (tells us which way a T market points)"""
    ev = collections.defaultdict(set)
    for f in ALLF:
        for x in csv.DictReader(open(D + f)):
            m = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"])
            if m:
                ev[x["event"]].add(float(m.group(1)))
    return ev
EV = strikes()


def band(y):
    return "tails 2-5c (we pick 2-4.6)" if y < 5 else "5-30c (we skip)" if y < 30 else "middles 30-80c (we pick)" if y <= 80 else "80-98c (we skip)"
URL = "https://previous-runs-api.open-meteo.com/v1/forecast"


def rows(files):
    out, seen = [], set()
    for f in files:
        if not os.path.exists(D + f):
            continue
        for x in csv.DictReader(open(D + f)):
            if x["type"] != "weather" or x["f0_through"] == "" or float(x["spread"] or 9) > 3:
                continue
            if not (2 <= float(x["yes_mid"]) <= 98) or x["series"] not in edges.HIGH_SERIES:
                continue
            m = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"])
            t = re.search(r"-T(-?\d+(?:\.\d+)?)$", x["ticker"])
            if m:
                x["_lo"], x["_hi"] = float(m.group(1)) - 0.5, float(m.group(1)) + 0.5
            elif t and EV.get(x["event"]):
                v = float(t.group(1))
                if v < min(EV[x["event"]]):
                    x["_lo"], x["_hi"] = -999, v - 0.5        # bottom bracket: below v
                elif v > max(EV[x["event"]]):
                    x["_lo"], x["_hi"] = v + 0.5, 999         # top bracket: above v
                else:
                    continue
            else:
                continue
            x["_band"] = band(float(x["yes_mid"]))
            out.append(x)
    out.sort(key=lambda x: x["entry"])
    keep = []
    for x in out:                                   # one row per market
        if x["ticker"] in seen:
            continue
        seen.add(x["ticker"]); keep.append(x)
    return keep


def day_of(x):
    return dt.datetime.strptime(x["ticker"].split("-")[1], "%y%b%d").date()


import json, concurrent.futures as cf
G = "https://gamma-api.polymarket.com"; C = "https://clob.polymarket.com"
CITY = {'KXHIGHNY': 'nyc', 'KXHIGHCHI': 'chicago', 'KXHIGHMIA': 'miami', 'KXHIGHTDAL': 'dallas', 'KXHIGHTATL': 'atlanta',
        'KXHIGHTSEA': 'seattle', 'KXHIGHLAX': 'los-angeles', 'KXHIGHAUS': 'austin', 'KXHIGHDEN': 'denver',
        'KXHIGHPHIL': 'philadelphia', 'KXHIGHTHOU': 'houston', 'KXHIGHTPHX': 'phoenix', 'KXHIGHTBOS': 'boston',
        'KXHIGHTSFO': 'san-francisco', 'KXHIGHTLV': 'las-vegas', 'KXHIGHTDC': 'washington-dc', 'KXHIGHTMIN': 'minneapolis'}
S = requests.Session()
def g(url, **p):
    for i in range(4):
        try:
            r = S.get(url, params=p, timeout=30)
            if r.status_code == 429: time.sleep(3 * (i + 1)); continue
            return r.json()
        except Exception: time.sleep(2 * (i + 1))
    return None
evc = {}
def event(ser, d):
    slug = f"highest-temperature-in-{CITY[ser]}-on-{d.strftime('%B').lower()}-{d.day}-{d.year}"
    if slug not in evc:
        r = g(G + "/events", slug=slug); evc[slug] = r[0] if r else None
    return evc[slug]
def ts(s):
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
DBG = collections.Counter()
def one(x):
    lo, hi = int(round(x["_lo"])), int(round(x["_hi"]))
    e = event(x["series"], day_of(x))
    if not e: DBG["no event"] += 1; return None
    mk = [k for k in e["markets"] if (k.get("groupItemTitle") or "").replace(" ", "") == f"{lo}-{hi}\u00b0F"]
    if not mk: DBG["no bracket"] += 1; return None
    tok = json.loads(mk[0]["clobTokenIds"])[0]
    t = ts(x["entry"])
    h = g(C + "/prices-history", market=tok, startTs=t - 6 * 3600, endTs=t + 600, fidelity=10)
    pts = [p for p in ((h or {}).get("history") or []) if p["t"] <= t + 600]
    if not pts:
        DBG["no price history"] += 1
        if DBG["no price history"] < 4: print("history sample", x["ticker"], str(h)[:300])
        return None
    DBG["ok"] += 1
    return (x["ticker"], pts[-1]["p"] * 100)
ly = [x for x in rows(LY) if 30 <= float(x["yes_mid"]) <= 80 and x["series"] in CITY]
py = [x for x in rows(PY) if 30 <= float(x["yes_mid"]) <= 80 and x["series"] in CITY]
P = {}
with cf.ThreadPoolExecutor(8) as ex:
    for r in ex.map(one, ly + py):
        if r: P[r[0]] = r[1]
mid = ly[len(ly) // 2]["entry"][:10]
W = {"first half": [x for x in ly if x["entry"][:10] < mid], "second half": [x for x in ly if x["entry"][:10] >= mid], "year before": py}
def st(rs):
    if len(rs) < 40: return f"few ({len(rs)})"
    c = p = w = 0
    for x in rs:
        k = float(x["no_price"]) + float(x["fee"]); c += k; p += (100 if x["result"] == "no" else 0) - k; w += x["result"] == "no"
    return f"win {w / len(rs):.0%}, {p / c:+.0%} ({len(rs)})"
out = ["# Weather middle picks vs Polymarket's price for the same bracket", "",
       "Lookup results: " + str(dict(DBG)), "",
       "Matched: " + str({k: sum(x["ticker"] in P for x in v) for k, v in W.items()}) + " of " + str({k: len(v) for k, v in W.items()}), "",
       "| Kapp YES minus Polymarket YES | " + " | ".join(W) + " |", "|---|" + "---|" * len(W)]
for lab, f in (("Polymarket 10+ pts lower (agrees YES too high)", lambda d: d >= 10), ("Polymarket 3-10 pts lower", lambda d: 3 <= d < 10),
               ("about equal (within 3)", lambda d: -3 < d < 3), ("Polymarket 3-10 pts higher", lambda d: -10 < d <= -3),
               ("Polymarket 10+ pts higher", lambda d: d <= -10)):
    out.append(f"| {lab} | " + " | ".join(st([x for x in v if x["ticker"] in P and f(float(x["yes_mid"]) - P[x["ticker"]])]) for v in W.values()) + " |")
open(D + "world_analysis.md", "w").write("\n".join(out) + "\n")
print("\n".join(out))
