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


CODE = {"NYC": "NY"}
def lowmap(series):
    c = edges.city_of(series); c = CODE.get(c, c)
    for s, v in edges.HIGH_SERIES.items():
        if edges.city_of(s) == c: return v
    return None


def fetch_min(series, start, end):
    """{date: forecast LOW issued 1 day before} in F, local standard time days"""
    lat, lon, tz = lowmap(series)[:3]
    import zoneinfo
    off = dt.datetime(2026, 1, 15, tzinfo=zoneinfo.ZoneInfo(tz)).utcoffset()
    out = {}
    s = start
    while s <= end:
        e = min(end, s + dt.timedelta(days=180)); h = None
        for attempt in range(5):
            try:
                r = requests.get(URL, timeout=60, params={"latitude": lat, "longitude": lon, "start_date": s.isoformat(),
                                 "end_date": e.isoformat(), "hourly": "temperature_2m_previous_day1",
                                 "temperature_unit": "fahrenheit", "timezone": "GMT"})
                if r.status_code == 429: time.sleep(30 * (attempt + 1)); continue
                r.raise_for_status(); h = r.json()["hourly"]; break
            except Exception as ex:
                print(series, s, ex); time.sleep(10 * (attempt + 1))
        if h:
            for t, v in zip(h["time"], h["temperature_2m_previous_day1"]):
                if v is None: continue
                d = (dt.datetime.fromisoformat(t) + off).date()
                if d not in out or v < out[d]: out[d] = v
        s = e + dt.timedelta(days=1); time.sleep(1)
    return out


def day_of(x):
    return dt.datetime.strptime(x["ticker"].split("-")[1], "%y%b%d").date()


rs = []
seen = set()
for f in LY + PY:
    if not os.path.exists(D + f): continue
    for x in csv.DictReader(open(D + f)):
        if not x["series"].startswith("KXLOW") or x["f0_through"] == "" or float(x["spread"] or 9) > 3: continue
        if not (30 <= float(x["yes_mid"]) <= 80) or lowmap(x["series"]) is None or x["ticker"] in seen: continue
        if not re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"]): continue
        seen.add(x["ticker"]); rs.append(x)
need = collections.defaultdict(list)
for x in rs: need[x["series"]].append(day_of(x))
F = {ser: fetch_min(ser, min(d) - dt.timedelta(days=1), max(d)) for ser, d in need.items()}
out = ["# Low temperature middles: model forecast of the low (made 1 day before)", "",
       f"Low middle picks: {len(rs)}, with a forecast: {sum(F.get(x['series'], {}).get(day_of(x)) is not None for x in rs)}", "",
       "## Raw forecasts (series,date,fmin)", "```"]
for ser, m in sorted(F.items()):
    for d, v in sorted(m.items()):
        out.append(f"{ser},{d},{round(v, 1)}")
out.append("```")
open(D + "sell_test.md", "w").write("\n".join(out) + "\n")
print("\n".join(out[:4]))
