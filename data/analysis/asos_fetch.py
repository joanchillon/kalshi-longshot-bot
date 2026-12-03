"""ASOS archive test, step 1: the day's temperature path at every settlement station.

From the Iowa Environmental Mesonet archive (routine and special reports), for each station and
each local standard-time day: the hourly running high and low, and the final high and low.
That lets us check offline how often the high so far at each hour of the day still gets beaten
later, and whether our same-day rules (6h cutoff, skipping brackets the high is close to) give
up winners or dodge losers.

Writes data/research/asos/asos_hourly.csv.gz (station, date, local hour, high so far, low so
far) and asos_daily.csv (final high and low per day).
"""
import csv, datetime as dt, gzip, io, os, sys, time, collections
from zoneinfo import ZoneInfo
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import edges

OUT = "data/research/asos"
os.makedirs(OUT, exist_ok=True)
START = os.environ.get("R_FROM", "2024-11-25")
END = os.environ.get("R_TO", "2026-12-03")
URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"

offs = {}
for series, (lat, lon, tz, *_r) in edges.HIGH_SERIES.items():
    c = edges.city_of(series)
    offs[edges.STATION_ICAO[c]] = (c, int(ZoneInfo(tz).utcoffset(dt.datetime(2025, 1, 15)).total_seconds() // 3600))

hourly = gzip.open(os.path.join(OUT, "asos_hourly.csv.gz"), "wt", newline="")
hw = csv.writer(hourly); hw.writerow(["station", "city", "date", "hour", "high_so_far_f", "low_so_far_f"])
daily = open(os.path.join(OUT, "asos_daily.csv"), "w", newline="")
dw = csv.writer(daily); dw.writerow(["station", "city", "date", "high_f", "low_f", "reports"])

for icao, (city, off) in sorted(offs.items()):
    sid = icao[1:]
    for attempt in range(4):
        try:
            r = requests.get(URL, params={"station": sid, "data": "tmpf", "tz": "Etc/UTC", "format": "onlycomma",
                                          "latlon": "no", "missing": "empty", "trace": "empty", "report_type": ["3", "4"],
                                          "sts": START + "T00:00Z", "ets": END + "T00:00Z"}, timeout=300)
            r.raise_for_status(); break
        except Exception as e:
            print(icao, "retry", e); time.sleep(20)
    else:
        continue
    days = collections.defaultdict(list)
    for row in csv.DictReader(io.StringIO(r.text)):
        if not row.get("tmpf"):
            continue
        t = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M") + dt.timedelta(hours=off)
        days[t.date()].append((t.hour + t.minute / 60, float(row["tmpf"])))
    for d, obs in sorted(days.items()):
        obs.sort()
        hi = lo = None; i = 0
        for h in range(24):
            while i < len(obs) and obs[i][0] < h + 1:
                v = obs[i][1]; hi = v if hi is None else max(hi, v); lo = v if lo is None else min(lo, v); i += 1
            if hi is not None:
                hw.writerow([icao, city, d, h, round(hi, 1), round(lo, 1)])
        dw.writerow([icao, city, d, round(max(v for _, v in obs), 1), round(min(v for _, v in obs), 1), len(obs)])
    print(icao, len(days), "days", flush=True)
    time.sleep(2)
hourly.close(); daily.close()
open(os.path.join(OUT, "README.md"), "w").write(
    f"# ASOS station history ({START} to {END})\n\nIEM archive, routine and special reports, local standard-time days.\n"
    "asos_daily.csv: final high and low. asos_hourly.csv.gz: high and low so far at the end of each local hour.\n")
