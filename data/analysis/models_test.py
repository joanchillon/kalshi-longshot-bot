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


MODELS = ["gfs_seamless", "ecmwf_ifs025", "icon_seamless"]


def fetch(series, start, end):
    """{date: {model: forecast high issued 1 day before}} in F, local standard time days"""
    lat, lon, tz = edges.HIGH_SERIES[series][:3]
    import zoneinfo
    off = dt.datetime(2026, 1, 15, tzinfo=zoneinfo.ZoneInfo(tz)).utcoffset()
    out = collections.defaultdict(dict)
    s = start
    while s <= end:
        e = min(end, s + dt.timedelta(days=180))
        h = None
        for attempt in range(5):
            try:
                r = requests.get(URL, timeout=60, params={
                    "latitude": lat, "longitude": lon, "start_date": s.isoformat(), "end_date": e.isoformat(),
                    "hourly": "temperature_2m_previous_day1", "models": ",".join(MODELS),
                    "temperature_unit": "fahrenheit", "timezone": "GMT"})
                if r.status_code == 429:
                    time.sleep(30 * (attempt + 1)); continue
                r.raise_for_status(); h = r.json()["hourly"]; break
            except Exception as ex:
                print(series, s, ex); time.sleep(10 * (attempt + 1))
        if h:
            for mdl in MODELS:
                vals = h.get(f"temperature_2m_previous_day1_{mdl}") or []
                for t, v in zip(h["time"], vals):
                    if v is None: continue
                    d = (dt.datetime.fromisoformat(t) + off).date()
                    if v > out[d].get(mdl, -999): out[d][mdl] = v
        s = e + dt.timedelta(days=1)
        time.sleep(1)
    return out


def stat(rs):
    c = p = w = 0
    for x in rs:
        k = float(x["no_price"]) + float(x["fee"]); c += k; p += (100 if x["result"] == "no" else 0) - k; w += x["result"] == "no"
    return f"win {w / len(rs):.0%}, {p / c:+.0%} ({len(rs)})" if len(rs) >= 40 else f"few ({len(rs)})"


ly, py = rows(LY), rows(PY)
ly = [x for x in ly if 30 <= float(x["yes_mid"]) <= 80]
py = [x for x in py if 30 <= float(x["yes_mid"]) <= 80]
need = collections.defaultdict(list)
for x in ly + py:
    need[x["series"]].append(day_of(x))
F = {ser: fetch(ser, min(d) - dt.timedelta(days=1), max(d)) for ser, d in need.items()}
mid = ly[len(ly) // 2]["entry"][:10]
W = {"first half": [x for x in ly if x["entry"][:10] < mid], "second half": [x for x in ly if x["entry"][:10] >= mid], "year before": py}
def feats(x):
    f = F.get(x["series"], {}).get(day_of(x), {})
    if len(f) < 3: return None
    c = (x["_lo"] + x["_hi"]) / 2
    dists = [abs(v - c) for v in f.values()]
    inside = sum(d < 1.5 for d in dists)
    spread = max(f.values()) - min(f.values())
    return inside, min(dists), spread
cov = {k: sum(feats(x) is not None for x in v) for k, v in W.items()}
out = ["# Weather middle picks vs three models (GFS, ECMWF, ICON; forecast made 1 day before)", "",
       f"Picks with all three models: {cov}. Win rate and profit per $1 of NO, cautious fills.", ""]
groups = [
    ("models whose forecast is in or next to the bracket", lambda f: f"{f[0]} of 3"),
    ("closest model to the bracket", lambda f: "under 1.5F" if f[1] < 1.5 else "1.5-3F" if f[1] < 3 else "3-5F" if f[1] < 5 else "5F+"),
    ("how much the models disagree", lambda f: "agree (<2F apart)" if f[2] < 2 else "2-4F apart" if f[2] < 4 else "4F+ apart"),
]
for title, fn in groups:
    out += [f"## By {title}", "", "| | " + " | ".join(W) + " |", "|---|" + "---|" * len(W)]
    vals = sorted({fn(feats(x)) for v in W.values() for x in v if feats(x)})
    for val in vals:
        out.append(f"| {val} | " + " | ".join(stat([x for x in v if feats(x) and fn(feats(x)) == val]) for v in W.values()) + " |")
    out.append("")
out += ["## All three models 3F+ away from the bracket and agreeing within 4F", "",
        "| | " + " | ".join(W) + " |", "|---|" + "---|" * len(W),
        "| that subset | " + " | ".join(stat([x for x in v if feats(x) and feats(x)[1] >= 3 and feats(x)[2] < 4]) for v in W.values()) + " |",
        "| all middles with models | " + " | ".join(stat([x for x in v if feats(x)]) for v in W.values()) + " |", ""]
out += ["", "## Raw forecasts (series,date,gfs,ecmwf,icon)", "```"]
for ser, m in sorted(F.items()):
    for d, f in sorted(m.items()):
        out.append(f"{ser},{d}," + ",".join("" if f.get(k) is None else str(round(f[k], 1)) for k in MODELS))
out.append("```")
open(D + "world_analysis.md", "w").write("\n".join(out) + "\n")
print("\n".join(out))
