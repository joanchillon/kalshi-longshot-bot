"""Would more weather sources change our weather picks for the better?
For each range-market weather pick in the year backtest, rebuild the day-ahead forecast
from several models (Open-Meteo previous runs) and replay the forecast veto with
different model sets. Writes data/forecast_test.md. Runs on GitHub (needs internet)."""
import csv, datetime as dt, math, os, re, time
from collections import defaultdict
import requests
import edges

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
H = {"User-Agent": "Mozilla/5.0"}
MODELS = ["gfs_seamless", "ecmwf_ifs025", "ncep_nbm_conus", "ncep_hrrr_conus", "gfs_hrrr", "icon_seamless", "gem_seamless"]
rows = [r for r in csv.DictReader(open(os.path.join(OUT, "backtest_picks.csv")))
        if r.get("live") == "True" and r["type"] == "weather" and float(r["yes_mid"]) <= 10.5]
MON = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}


def parse(r):
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})-B(-?[\d.]+)$", r["ticker"])
    if not m:
        return None
    day = dt.date(2000 + int(m.group(1)), MON[m.group(2)], int(m.group(3)))
    mid = float(m.group(4))          # B55.5 = the 55-56 bracket
    return day, {"strike_type": "between", "floor_strike": math.floor(mid), "cap_strike": math.floor(mid) + 1}


picks = []
for r in rows:
    p = parse(r)
    if p and r["series"].startswith("KXHIGH") and edges.station_for(r["series"]):
        picks.append((r, p[0], p[1]))
print(len(picks), "range high-temp picks to test")

# day-ahead forecast daily max per city per day, per model
fc = defaultdict(dict)        # (city, model) -> {date: max}
cities = {}
for r, day, mk in picks:
    cities[edges.city_of(r["series"])] = edges.station_for(r["series"])
start = min(b[1] for b in picks) - dt.timedelta(days=2)
end = max(b[1] for b in picks) + dt.timedelta(days=1)
available = set()
for city, st in cities.items():
    off = edges._std_offset_hours(st[2])
    for model in MODELS:
        try:
            d = requests.get(edges.PREV_RUNS_URL, params={
                "latitude": st[0], "longitude": st[1], "hourly": "temperature_2m_previous_day1",
                "models": model, "temperature_unit": "fahrenheit", "timezone": "GMT",
                "start_date": start.isoformat(), "end_date": end.isoformat()}, headers=H, timeout=90).json()
        except Exception as e:
            print(city, model, "failed", e)
            continue
        h = d.get("hourly", {})
        key = next((k for k in h if k.startswith("temperature_2m_previous_day1")), None)
        if not key or not any(v is not None for v in h.get(key, [])):
            print(city, model, "no data", str(d.get("reason", ""))[:80])
            continue
        available.add(model)
        by = defaultdict(list)
        for t, v in zip(h["time"], h[key]):
            if v is None:
                continue
            ts = dt.datetime.fromisoformat(t) + dt.timedelta(hours=off)     # local standard time
            by[ts.date()].append(v)
        fc[(city, model)] = {k: max(v) for k, v in by.items() if len(v) >= 20}
        time.sleep(0.4)
print("models with data:", sorted(available))


def roi(rs):
    if not rs:
        return "-", 0
    s = sum(int(r["no_price"]) + int(r["fee"]) for r in rs)
    p = sum((100 if r["result"] == "no" else 0) - int(r["no_price"]) - int(r["fee"]) for r in rs)
    return f"{p / s:+.2%}", p / 100


def run(models, sigma=2.5):
    kept, vetoed = [], []
    for r, day, mk in picks:
        city = edges.city_of(r["series"])
        probs = []
        for m in models:
            v = fc.get((city, m), {}).get(day)
            if v is not None:
                probs.append(edges.rounded_prob(mk, v, sigma))
        if probs and max(probs) * 100 >= float(r["yes_mid"]):
            vetoed.append(r)
        else:
            kept.append(r)
    return kept, vetoed


lines = ["# Weather sources test", f"{len(picks)} range high-temperature picks, day-ahead forecasts. Veto = skip a pick when "
         "any listed model says the bracket is at least as likely as its price.\n",
         "| models used to veto | picks kept | profit per $1 kept | total profit (1 contract each) | picks vetoed | vetoed picks' profit per $1 |",
         "|---|---|---|---|---|---|"]
sets = [[], ["gfs_seamless"], ["ecmwf_ifs025"], ["gfs_seamless", "ecmwf_ifs025"]]
for extra in sorted(available - {"gfs_seamless", "ecmwf_ifs025"}):
    sets += [[extra], ["gfs_seamless", "ecmwf_ifs025", extra]]
if len(available) > 2:
    sets.append(sorted(available))
for s_ in sets:
    k, v = run(s_)
    rk, pk = roi(k)
    rv, _ = roi(v)
    lines.append(f"| {', '.join(s_) or 'none (no veto)'} | {len(k)} | {rk} | ${pk:+.0f} | {len(v)} | {rv} |")
lines.append("\nSame with a wider forecast error (sigma 3.5F):\n\n| models | kept | profit per $1 | total | vetoed | vetoed profit per $1 |\n|---|---|---|---|---|---|")
for s_ in sets[1:]:
    k, v = run(s_, 3.5)
    rk, pk = roi(k)
    rv, _ = roi(v)
    lines.append(f"| {', '.join(s_)} | {len(k)} | {rk} | ${pk:+.0f} | {len(v)} | {rv} |")
open(os.path.join(OUT, "forecast_test.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
