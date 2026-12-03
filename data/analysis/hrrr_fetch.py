"""HRRR archive test, step 1: rebuild what HRRR said the day before.

For every weather city and every day in the backtest window, take the 12Z HRRR run from the
day before (out by about 13:30Z, before our picks for that day are placed), read the 2 m
temperature at the settlement station for every hour of the local standard-time day, and save
the forecast daily high and low. Free NOAA archive on AWS, only the one field is downloaded
(byte ranges from the .idx file).

Writes data/research/hrrr/hrrr_daily.csv (raw, one row per city and day) as it goes, so a
second run picks up where a timed out one stopped. Scoring against our picks runs offline.
"""
import csv, datetime as dt, os, sys, time, io
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import edges

OUT = "data/research/hrrr"
os.makedirs(OUT, exist_ok=True)
PATH = os.path.join(OUT, "hrrr_daily.csv")
BUCKET = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
START = dt.date.fromisoformat(os.environ.get("R_FROM", "2024-11-25"))
END = dt.date.fromisoformat(os.environ.get("R_TO", "2026-12-02"))
STOP_AT = time.time() + float(os.environ.get("R_MINUTES", "300")) * 60
S = requests.Session()

CITIES = {}
for series, (lat, lon, tz, *_r) in edges.HIGH_SERIES.items():
    off = ZoneInfo(tz).utcoffset(dt.datetime(2025, 1, 15))      # climate day = local standard time
    CITIES[edges.city_of(series)] = (lat, lon, int(off.total_seconds() // 3600))


def field(run, fh):
    """2 m temperature grid (Kelvin, numpy array) from one HRRR file, or None."""
    import pygrib
    base = f"{BUCKET}/hrrr.{run:%Y%m%d}/conus/hrrr.t{run:%H}z.wrfsfcf{fh:02d}.grib2"
    for _ in range(3):
        try:
            idx = S.get(base + ".idx", timeout=30)
            if idx.status_code == 404:
                return None
            lines = idx.text.splitlines()
            for i, l in enumerate(lines):
                if ":TMP:2 m above ground:" in l:
                    a = int(l.split(":")[1])
                    b = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else ""
                    r = S.get(base, headers={"Range": f"bytes={a}-{b}"}, timeout=60)
                    r.raise_for_status()
                    g = pygrib.fromstring(r.content)
                    return g.values
            return None
        except Exception:
            time.sleep(3)
    return None


NEAR = None


def nearest():
    import pygrib, numpy as np
    run = dt.datetime(START.year, START.month, START.day, 12) - dt.timedelta(days=1)
    base = f"{BUCKET}/hrrr.{run:%Y%m%d}/conus/hrrr.t12z.wrfsfcf18.grib2"
    lines = S.get(base + ".idx", timeout=30).text.splitlines()
    for i, l in enumerate(lines):
        if ":TMP:2 m above ground:" in l:
            a = int(l.split(":")[1]); b = int(lines[i + 1].split(":")[1]) - 1
            g = pygrib.fromstring(S.get(base, headers={"Range": f"bytes={a}-{b}"}, timeout=60).content)
            la, lo = g.latlons()
            out = {}
            for c, (lat, lon, _o) in CITIES.items():
                d = (la - lat) ** 2 + ((lo - lon) * np.cos(np.radians(lat))) ** 2
                out[c] = np.unravel_index(np.argmin(d), d.shape)
            return out


def day(d):
    """{city: (high_f, low_f, hours)} for local day d from the 12Z run of d-1."""
    run = dt.datetime(d.year, d.month, d.day, 12) - dt.timedelta(days=1)
    temps = {c: [] for c in CITIES}
    # local standard day spans 05Z..08Z(+1) across US zones: forecast hours 17..44
    def get(fh):
        return fh, field(run, fh)
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(get, range(17, 45)))
    for fh, vals in res:
        if vals is None:
            continue
        valid = run + dt.timedelta(hours=fh)
        for c, (lat, lon, off) in CITIES.items():
            local = valid + dt.timedelta(hours=off)
            if local.date() == d:
                k = float(vals[NEAR[c]]); temps[c].append(k * 9 / 5 - 459.67)
    return {c: (round(max(v), 1), round(min(v), 1), len(v)) for c, v in temps.items() if len(v) >= 20}


def main():
    global NEAR
    done = set()
    if os.path.exists(PATH):
        for r in csv.DictReader(open(PATH)):
            done.add(r["date"])
    new = not os.path.exists(PATH)
    f = open(PATH, "a", newline="")
    w = csv.writer(f)
    if new:
        w.writerow(["date", "city", "run", "hrrr_high_f", "hrrr_low_f", "hours"])
    NEAR = nearest()
    d, n = START, 0
    while d <= END and time.time() < STOP_AT:
        if str(d) not in done:
            out = day(d)
            for c, (hi, lo, h) in sorted(out.items()):
                w.writerow([d, c, f"{d - dt.timedelta(days=1)}T12Z", hi, lo, h])
            f.flush(); n += 1
            if n % 20 == 0:
                print(d, len(out), "cities", flush=True)
        d += dt.timedelta(days=1)
    f.close()
    rows = list(csv.DictReader(open(PATH)))
    open(os.path.join(OUT, "README.md"), "w").write(
        f"# HRRR archive, day-before 12Z run\n\nRows: {len(rows)} (city-days), dates {min(r['date'] for r in rows)} "
        f"to {max(r['date'] for r in rows)}. Last run stopped at {d} "
        f"({'complete' if d > END else 'time limit, rerun to continue'}).\n")
    print("done through", d, "rows", len(rows))


if __name__ == "__main__":
    main()
