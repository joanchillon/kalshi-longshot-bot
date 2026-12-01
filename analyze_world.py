"""Join backtest bets with real-world data and see what matters. Runs on GitHub (needs internet).
Writes data/world_analysis.md.
  * markets calm or nervous: VIX (stocks), OVX (oil), GVZ (gold), Deribit DVOL (crypto)
  * weather: was it a rainy or windy day at the station?
  * gas: were wholesale gasoline futures (RB=F) moving up or down?
"""
import csv, datetime as dt, json, os, time
from collections import defaultdict
import requests
import edges, models, subcats

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
rows = [r for r in csv.DictReader(open(os.path.join(OUT, "backtest_bets.csv"))) if r.get("live") == "True"]
H = {"User-Agent": "Mozilla/5.0"}


def st(rs):
    n = len(rs)
    if not n:
        return None
    s = sum(int(r["no_price"]) + int(r["fee"]) for r in rs)
    p = sum((100 if r["result"] == "no" else 0) - int(r["no_price"]) - int(r["fee"]) for r in rs)
    x = [((100 if r["result"] == "no" else 0) - int(r["no_price"]) - int(r["fee"])) / (int(r["no_price"]) + int(r["fee"])) for r in rs]
    mu = sum(x) / n
    sd = (sum((v - mu) ** 2 for v in x) / max(n - 1, 1)) ** .5
    return n, p / s, (mu / (sd / n ** .5) if sd else 0)


def table(title, groups, lines):
    lines.append(f"\n### {title}\n\n| group | bets | profit | z | 1st half | 2nd half |\n|---|---|---|---|---|---|")
    for k in sorted(groups):
        v = groups[k]
        res = st(v)
        if not res or res[0] < 40:
            continue
        a = st([r for r in v if r["entry"] < "2026-06-01"])
        b = st([r for r in v if r["entry"] >= "2026-06-01"])
        f = lambda q: f"{q[1]:+.1%}" if q and q[0] >= 20 else ""
        lines.append(f"| {k} | {res[0]} | {res[1]:+.1%} | {res[2]:+.1f} | {f(a)} | {f(b)} |")


def daily_yahoo(sym):
    d = requests.get(models.YAHOO + requests.utils.quote(sym), params={"interval": "1d", "range": "2y"},
                     headers=H, timeout=30).json()["chart"]["result"][0]
    return {dt.date.fromtimestamp(t).isoformat(): c for t, c in zip(d["timestamp"], d["indicators"]["quote"][0]["close"]) if c}


def daily_dvol(cur):
    end = int(time.time() * 1000)
    out = {}
    start = end - 400 * 86400 * 1000
    while start < end:
        b = min(end, start + 900 * 86400 * 1000)
        d = requests.get(f"{models.DERIBIT}/get_volatility_index_data", params={
            "currency": cur, "start_timestamp": start, "end_timestamp": b, "resolution": "1D"}, timeout=30).json()
        for row in d.get("result", {}).get("data", []):
            out[dt.date.fromtimestamp(row[0] / 1000).isoformat()] = row[4]
        start = b
    return out


def regime(series_map, day):
    """'calm', 'normal', 'nervous' vs the past year + 'spiking' if up 15%+ from 5 days before."""
    keys = sorted(k for k in series_map if k <= day)
    if len(keys) < 60:
        return None
    now = series_map[keys[-1]]
    past = [series_map[k] for k in keys[-252:]]
    rank = sum(v <= now for v in past) / len(past)
    prev = series_map[keys[-6]] if len(keys) >= 6 else now
    tag = "calm (bottom third)" if rank < 1 / 3 else "normal" if rank < 2 / 3 else "nervous (top third)"
    return tag, ("spiking (+15% in 5 days)" if now > prev * 1.15 else "not spiking")


lines = ["# Real-world data vs our results", f"Run {dt.datetime.utcnow():%Y-%m-%d %H:%M} UTC, {len(rows)} bets.\n"]

# ---- fear gauges
gauges = {}
for name, fn in [("VIX", lambda: daily_yahoo("^VIX")), ("OVX", lambda: daily_yahoo("^OVX")),
                 ("GVZ", lambda: daily_yahoo("^GVZ")), ("DVOL", lambda: daily_dvol("BTC"))]:
    try:
        gauges[name] = fn()
        print(name, len(gauges[name]), "days")
    except Exception as e:
        print(name, "failed", e)


def gauge_for(r):
    grp, sub = subcats.label(r["series"], r["type"])
    if grp == "Crypto":
        return "DVOL"
    if grp == "Commodities":
        return "GVZ" if sub == "Metals" else "OVX"
    if grp in ("Stocks", "FX & rates"):
        return "VIX"
    if r["type"] == "weather":
        return None
    return "VIX"


lvl, spk = defaultdict(list), defaultdict(list)
for r in rows:
    g = gauge_for(r)
    if not g or g not in gauges:
        continue
    res = regime(gauges[g], r["entry"][:10])
    if not res:
        continue
    grp = subcats.label(r["series"], r["type"])[0]
    lvl[f"{grp}: {res[0]}"].append(r)
    lvl[f"ALL markets-driven: {res[0]}"].append(r)
    spk[f"ALL markets-driven: {res[1]}"].append(r)
    spk[f"{grp}: {res[1]}"].append(r)
table("Fear gauge level when we bet (vs its past year)", lvl, lines)
table("Fear gauge spiking when we bet", spk, lines)

# ---- weather: rain and wind on the day
wx = defaultdict(dict)
cities = {}
for r in rows:
    if r["type"] == "weather" and edges.station_for(r["series"]):
        cities[edges.city_of(r["series"])] = edges.station_for(r["series"])
for c, s in cities.items():
    try:
        d = requests.get(edges.ARCHIVE_URL, params={"latitude": s[0], "longitude": s[1],
                         "start_date": "2025-11-01", "end_date": (dt.date.today() - dt.timedelta(days=6)).isoformat(),
                         "daily": "precipitation_sum,wind_speed_10m_max,cloud_cover_mean,temperature_2m_max",
                         "precipitation_unit": "inch", "wind_speed_unit": "mph", "temperature_unit": "fahrenheit",
                         "timezone": s[2]}, headers=H, timeout=60).json()["daily"]
        for i, t in enumerate(d["time"]):
            wx[c][t] = {k: d[k][i] for k in d if k != "time"}
        time.sleep(0.3)
    except Exception as e:
        print("weather history failed", c, e)
rain, wind, cloud, swing = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
MON = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
for r in rows:
    if r["type"] != "weather":
        continue
    day = edges._event_day(r["event"])
    c = edges.city_of(r["series"])
    w = wx.get(c, {}).get(day.isoformat() if day else "")
    if not w:
        continue
    p, wi, cl = w.get("precipitation_sum") or 0, w.get("wind_speed_10m_max") or 0, w.get("cloud_cover_mean")
    rain["dry day" if p < 0.01 else "light rain" if p < 0.25 else "rainy day (0.25in+)"].append(r)
    wind["calm (<15 mph)" if wi < 15 else "breezy (15-25)" if wi < 25 else "windy (25+ mph)"].append(r)
    if cl is not None:
        cloud["clear (<30% cloud)" if cl < 30 else "partly (30-70%)" if cl < 70 else "overcast (70%+)"].append(r)
    prev = wx[c].get((day - dt.timedelta(days=1)).isoformat()) if day else None
    if prev and prev.get("temperature_2m_max") is not None and w.get("temperature_2m_max") is not None:
        dlt = abs(w["temperature_2m_max"] - prev["temperature_2m_max"])
        swing["steady (<4F vs day before)" if dlt < 4 else "changing (4-10F)" if dlt < 10 else "big swing (10F+, front)"].append(r)
table("Weather: rain on the day", rain, lines)
table("Weather: wind on the day", wind, lines)
table("Weather: clouds on the day", cloud, lines)
table("Weather: temperature swing from the day before (fronts)", swing, lines)

# ---- gas vs wholesale futures
try:
    rb = daily_yahoo("RB=F")
    gas = defaultdict(list)
    for r in rows:
        if not r["series"].startswith(("KXAAAGAS", "KXGAS")):
            continue
        day = r["entry"][:10]
        keys = sorted(k for k in rb if k <= day)
        if len(keys) < 11:
            continue
        chg = rb[keys[-1]] / rb[keys[-11]] - 1
        shape = r["ticker"].rsplit("-", 1)[-1]
        gas["wholesale up 3%+ in 2 weeks" if chg > .03 else "wholesale down 3%+" if chg < -.03 else "wholesale flat"].append(r)
    table("Gas: wholesale gasoline futures over the prior 2 weeks", gas, lines)
except Exception as e:
    print("RB failed", e)

open(os.path.join(OUT, "world_analysis.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
