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


def fetch(series, start, end):
    """{date: (forecast high issued 1 day before, 2 days before)} in F, local standard time days"""
    lat, lon, tz = edges.HIGH_SERIES[series][:3]
    import zoneinfo
    off = dt.datetime(2026, 1, 15, tzinfo=zoneinfo.ZoneInfo(tz)).utcoffset()
    out = {}
    s = start
    while s <= end:
        e = min(end, s + dt.timedelta(days=180))
        for attempt in range(5):
            try:
                r = requests.get(URL, timeout=60, params={
                    "latitude": lat, "longitude": lon, "start_date": s.isoformat(), "end_date": e.isoformat(),
                    "hourly": "temperature_2m_previous_day1,temperature_2m_previous_day2", "models": "ncep_nbm_conus",
                    "temperature_unit": "fahrenheit", "timezone": "GMT"})
                if r.status_code == 429:
                    time.sleep(30 * (attempt + 1)); continue
                r.raise_for_status()
                h = r.json()["hourly"]
                break
            except Exception as ex:
                print(series, s, ex); time.sleep(10 * (attempt + 1)); h = None
        if h:
            mx = collections.defaultdict(lambda: [None, None])
            for t, a, b in zip(h["time"], h["temperature_2m_previous_day1"], h["temperature_2m_previous_day2"]):
                d = (dt.datetime.fromisoformat(t) + off).date()
                for i, v in ((0, a), (1, b)):
                    if v is not None and (mx[d][i] is None or v > mx[d][i]):
                        mx[d][i] = v
            out.update(mx)
        s = e + dt.timedelta(days=1)
        time.sleep(1)
    return out


def cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def pnl(x):
    c = float(x["no_price"]) + float(x["fee"])
    return c, (100 if x["result"] == "no" else 0) - c


def stat(rs):
    c = p = 0
    for x in rs:
        a, b = pnl(x); c += a; p += b
    return f"{p / c:+.0%} ({len(rs)})" if len(rs) >= 40 else f"few ({len(rs)})"


ly, py = rows(LY), rows(PY)
allr = ly + py
need = collections.defaultdict(list)
for x in allr:
    need[x["series"]].append(day_of(x))
F = {}
for ser, days in need.items():
    F[ser] = fetch(ser, min(days) - dt.timedelta(days=1), max(days))
    print(ser, len(F[ser]), flush=True)
for x in allr:
    f = F.get(x["series"], {}).get(day_of(x))
    x["_f1"], x["_f2"] = (f or (None, None))
mid = ly[len(ly) // 2]["entry"][:10]
W = {"first half": [x for x in ly if x["entry"][:10] < mid], "second half": [x for x in ly if x["entry"][:10] >= mid], "year before": py}
cov = {k: sum(x["_f1"] is not None for x in v) for k, v in W.items()}

# spread of the forecast error, fitted on the first half: which bracket won tells us the high
# only loosely, so fit sigma by maximizing the likelihood of YES/NO outcomes for our brackets
def ll(sig, rs, key):
    s = 0
    for x in rs:
        f = x[key]
        if f is None: continue
        p = cdf((x["_hi"] - f) / sig) - cdf((x["_lo"] - f) / sig)
        p = min(max(p, 1e-4), 1 - 1e-4)
        s += math.log(p if x["result"] == "yes" else 1 - p)
    return s
fit = {}
for key in ("_f1", "_f2"):
    fit[key] = max((ll(s / 10, W["first half"], key), s / 10) for s in range(10, 80))[1]

def ystat(rs):
    """buying YES with a resting order at the YES bid instead"""
    c = p = n = 0
    for x in rs:
        if x.get("fy_touch", "") in ("", None) or x.get("yes_bid_c", "") in ("", "0", "0.0"): continue
        k = float(x["yes_bid_c"]) + float(x["fee"]); c += k; p += (100 if x["result"] == "yes" else 0) - k; n += 1
    return f"{p / c:+.0%} ({n})" if n >= 40 else f"few ({n})"

sig = fit["_f1"]
def chance(x):
    f = x["_f1"]
    if f is None: return None
    return (cdf((x["_hi"] - f) / sig) - cdf((x["_lo"] - f) / sig)) * 100
def gap(x):
    p = chance(x)
    if p is None: return None
    e = float(x["yes_mid"]) - p
    return ("a YES cheap: market 10+ pts under model" if e <= -10 else "b YES fair: within 10 pts" if e < 10
            else "c YES overpriced 10-30 pts" if e < 30 else "d YES overpriced 30+ pts")
out = ["# NBM test: weather high-temperature markets vs the NOAA National Blend of Models (forecast made 1 day before)", "",
       f"Markets with a forecast: {cov}. Forecast error spread fitted on the first half: {sig:.1f}F.",
       "Profit per $1, cautious fills. NO = our usual resting NO order; YES = resting order at the YES bid.", ""]
for b in sorted({x["_band"] for x in allr}):
    out += [f"## {b}", "", "| Market vs model | side | " + " | ".join(W) + " |", "|---|---|" + "---|" * len(W)]
    out.append("| all | NO | " + " | ".join(stat([x for x in v if x["_band"] == b]) for v in W.values()) + " |")
    for g in sorted({gap(x) for x in allr if x["_band"] == b} - {None}):
        sel = lambda x: x["_band"] == b and gap(x) == g
        out.append(f"| {g[2:]} | NO | " + " | ".join(stat([x for x in v if sel(x)]) for v in W.values()) + " |")
        if g.startswith("a"):
            out.append(f"| {g[2:]} | YES | " + " | ".join(ystat([x for x in v if sel(x)]) for v in W.values()) + " |")
    out.append("")
out += ["", "## Raw forecasts (series,date,f1,f2)", "```"]
for ser, m in sorted(F.items()):
    for d, (a, b) in sorted(m.items()):
        out.append(f"{ser},{d},{'' if a is None else round(a, 1)},{'' if b is None else round(b, 1)}")
out.append("```")
open(D + "world_analysis.md", "w").write("\n".join(out) + "\n")
print("\n".join(out[:60]))
