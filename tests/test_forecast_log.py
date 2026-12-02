import os, sys, tempfile, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import forecast_log, edges

d = tempfile.mkdtemp()
calls = []
def get(url):
    calls.append(url)
    if url.startswith("https://api.weather.gov/points/"):
        return {"properties": {"forecast": "F:" + url[-20:]}}
    return {"properties": {"updateTime": "2026-12-02T12:00:00+00:00", "periods": [
        {"startTime": f"2026-12-0{2 + i // 2}T{'06' if i % 2 else '18'}:00:00-05:00", "isDaytime": not i % 2,
         "temperature": 40 + i, "probabilityOfPrecipitation": {"value": None if i == 0 else 20}} for i in range(8)]}}

n = forecast_log.run(d, get=get, now=1_000_000)
cities = len(edges.HIGH_SERIES)
assert n == cities * forecast_log.PERIODS, n
rows = list(csv.DictReader(open(os.path.join(d, "nws_forecasts.csv"))))
assert len(rows) == n and rows[0]["rain_pct"] == "0" and rows[1]["rain_pct"] == "20" and rows[0]["is_day"] == "1"
# not again within 6 hours, and grid lookups are cached across runs
assert forecast_log.run(d, get=get, now=1_000_000 + 3600) == 0
before = sum(c.startswith("https") for c in calls)
assert forecast_log.run(d, get=get, now=1_000_000 + 7 * 3600) == n
assert sum(c.startswith("https") for c in calls) == before, "points looked up again"
assert len(list(csv.DictReader(open(os.path.join(d, "nws_forecasts.csv"))))) == 2 * n
print("forecast log ok")
