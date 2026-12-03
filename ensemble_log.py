"""Builds our own archive of ensemble forecasts (GFS 31 members, ECMWF 51 members) for every
weather city, so in a few weeks we can test what other weather engines do: count how many
ensemble members land in each bracket instead of using a fixed normal curve.

No free archive keeps past ensemble forecasts as they were at the time, so we save them now.
Runs inside the GitHub sync (remote_run.py), never on the trading server. Every 6 hours it
saves the next 3 days of daily high and low per member to data/ensemble_forecasts.csv.
Free, no key (Open-Meteo ensemble API).
"""
import csv, json, os, time
import requests
import edges

URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
MODELS = {"gfs025": "gfs", "ecmwf_ifs025": "ecmwf"}
TAGS = {"gfs": ("gfs", "gefs", "ncep"), "ecmwf": ("ecmwf",)}   # how each model shows up in column names
MIN_SHARE = 0.8          # retry next sync unless most cities came back
FIELDS = ["logged_at", "series", "model", "day", "var", "n", "mean", "members"]
EVERY_S = 6 * 3600
DAYS = 3


def _get(params):
    r = requests.get(URL, params=params, headers=edges.UA, timeout=12)
    r.raise_for_status()
    return r.json()


def _rows(series, j, stamp):
    daily = j.get("daily") or {}
    days = daily.get("time") or []
    out = []
    for short in MODELS.values():
        for var, api in (("high", "temperature_2m_max"), ("low", "temperature_2m_min")):
            cols = [v for k, v in daily.items() if k.startswith(api) and any(t in k for t in TAGS[short])]
            if not cols and var == "high":
                print("ensemble: no", short, "columns; got", sorted({k[len(api):] for k in daily if k.startswith(api)})[:4])
            for i, day in enumerate(days):
                vals = sorted(round(c[i], 1) for c in cols if i < len(c) and c[i] is not None)
                if not vals:
                    continue
                out.append({"logged_at": stamp, "series": series, "model": short, "day": day, "var": var,
                            "n": len(vals), "mean": round(sum(vals) / len(vals), 2),
                            "members": ";".join(str(v) for v in vals)})
    return out


def run(data_dir, get=None, now=None):
    """Returns the number of rows added (0 when it isn't time yet)."""
    get = get or _get
    now = now or time.time()
    state_path = os.path.join(data_dir, "ensemble_state.json")
    try:
        with open(state_path) as f:
            state = json.load(f)
    except Exception:
        state = {}
    if now - state.get("last", 0) < EVERY_S:
        return 0
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    rows, ok, fails = [], 0, 0
    for series, info in edges.HIGH_SERIES.items():
        if fails >= 2 and not ok:
            break                       # the service is down: don't hold up the sync

        lat, lon, tz = info[:3]
        try:
            j = get({"latitude": lat, "longitude": lon, "timezone": tz, "forecast_days": DAYS,
                     "daily": "temperature_2m_max,temperature_2m_min", "temperature_unit": "fahrenheit",
                     "models": ",".join(MODELS)})
            rows += _rows(series, j, stamp)
            ok += 1
        except Exception as e:
            fails += 1
            print("ensemble forecast", series, e)
        time.sleep(0 if get is not _get else 0.5)
    path = os.path.join(data_dir, "ensemble_forecasts.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)
    if ok >= MIN_SHARE * len(edges.HIGH_SERIES):
        state["last"] = now
    with open(state_path, "w") as f:
        json.dump(state, f, indent=1)
    return len(rows)
