"""MOS archive test, step 1: what NOAA's station guidance said the day before.

From the Iowa Environmental Mesonet MOS archive, for each settlement station: the GFS MOS (MAV)
and NAM MOS 12Z runs from the day before, with their max (daytime) and min (overnight)
temperature for the target day. Raw rows are saved as downloaded, plus one row per station-day.

Writes data/research/mos/mos_raw_<model>.csv.gz and mos_daily.csv.
"""
import csv, datetime as dt, gzip, io, os, sys, time
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import edges

OUT = "data/research/mos"
os.makedirs(OUT, exist_ok=True)
START = dt.date.fromisoformat(os.environ.get("R_FROM", "2024-11-24"))
END = dt.date.fromisoformat(os.environ.get("R_TO", "2026-12-03"))
URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/mos.py"
STATIONS = sorted(set(edges.STATION_ICAO.values()))

daily = {}
for model in ("GFS", "NAM"):
    raw = gzip.open(os.path.join(OUT, f"mos_raw_{model}.csv.gz"), "wt", newline="")
    header = None
    for st in STATIONS:
        a = START
        while a < END:                                    # quarter by quarter, the archive caps big requests
            b = min(END, a + dt.timedelta(days=92))
            for attempt in range(4):
                try:
                    r = requests.get(URL, params={"station": st, "model": model, "sts": f"{a}T00:00Z",
                                                  "ets": f"{b}T00:00Z", "format": "csv"}, timeout=180)
                    r.raise_for_status(); break
                except Exception as e:
                    print(st, model, a, "retry", e); time.sleep(15)
            else:
                a = b; continue
            rows = list(csv.DictReader(io.StringIO(r.text)))
            if rows and header is None:
                header = list(rows[0].keys()); w = csv.DictWriter(raw, fieldnames=header); w.writeheader()
            for row in rows:
                if header:
                    w.writerow({k: row.get(k, "") for k in header})
                rt = row.get("runtime", ""); ft = row.get("ftime", ""); nx = row.get("n_x") or row.get("tmp")
                if not rt.endswith("12:00:00+00") and " 12:00" not in rt:
                    continue
                key = row.get("n_x")
                if not key:
                    continue
                run = dt.datetime.fromisoformat(rt[:19]); f = dt.datetime.fromisoformat(ft[:19])
                target = (run + dt.timedelta(days=1)).date()
                rec = daily.setdefault((st, model, target), {})
                if f.hour == 0 and f.date() == target + dt.timedelta(days=1):
                    rec["max"] = float(key)                   # daytime max of the target day
                elif f.hour == 12 and f.date() == target:
                    rec["min"] = float(key)                   # overnight min ending that morning
            a = b
            time.sleep(1)
        print(model, st, flush=True)
    raw.close()

with open(os.path.join(OUT, "mos_daily.csv"), "w", newline="") as f:
    w = csv.writer(f); w.writerow(["station", "model", "date", "run", "max_f", "min_f"])
    for (st, model, d), rec in sorted(daily.items()):
        w.writerow([st, model, d, f"{d - dt.timedelta(days=1)}T12Z", rec.get("max", ""), rec.get("min", "")])
open(os.path.join(OUT, "README.md"), "w").write(
    f"# MOS and LAMP archive ({START} to {END})\n\nGFS MOS and NAM MOS 12Z runs from the day before.\n"
    "mos_daily.csv: max (daytime of the target day) and min (overnight before it). Raw downloads in mos_raw_*.csv.gz.\n")
print("station-days", len(daily))
