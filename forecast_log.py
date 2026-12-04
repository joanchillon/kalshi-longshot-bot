"""Builds our own archive of NWS forecasts for every weather city, so later we can test
trading against the forecast the market was actually trading on.

Runs inside the GitHub sync (remote_run.py), never on the trading server. Every 6 hours it
saves the next 3 days (6 day/night periods) of temperature and rain chance per city to
data/nws_forecasts.csv. Free, no key: api.weather.gov only asks for a User-Agent.
"""
import csv, json, os, time
import requests
import edges

FIELDS = ["logged_at", "series", "nws_updated", "period_start", "is_day", "temp_f", "rain_pct"]
EVERY_S = 6 * 3600
PERIODS = 6


def _get(url):
    r = requests.get(url, headers=edges.UA, timeout=20)
    r.raise_for_status()
    return r.json()


def run(data_dir, get=None, now=None):
    """Returns the number of rows added (0 when it isn't time yet)."""
    get = get or _get
    now = now or time.time()
    state_path = os.path.join(data_dir, "nws_forecast_state.json")
    try:
        with open(state_path) as f:
            state = json.load(f)
    except Exception:
        state = {}
    if now - state.get("last", 0) < EVERY_S:
        return 0
    urls = state.setdefault("urls", {})
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    rows = []
    ok = 0
    for series, info in edges.HIGH_SERIES.items():
        try:
            if series not in urls:
                lat, lon = info[:2]
                urls[series] = get(f"https://api.weather.gov/points/{lat},{lon}")["properties"]["forecast"]
            props = get(urls[series])["properties"]
            for p in props.get("periods", [])[:PERIODS]:
                rain = (p.get("probabilityOfPrecipitation") or {}).get("value")
                rows.append({"logged_at": stamp, "series": series,
                             "nws_updated": props.get("updateTime") or props.get("generatedAt") or "",
                             "period_start": p.get("startTime", ""), "is_day": int(bool(p.get("isDaytime"))),
                             "temp_f": p.get("temperature", ""), "rain_pct": 0 if rain is None else rain})
            ok += 1
        except Exception as e:
            urls.pop(series, None)          # grid can move: look it up again next time
            print("nws forecast", series, e)
    path = os.path.join(data_dir, "nws_forecasts.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)
    if ok >= 0.8 * len(edges.HIGH_SERIES):  # most cities came back: done for 6 hours,
        state["last"] = now                 # otherwise try again next sync
    with open(state_path, "w") as f:
        json.dump(state, f, indent=1)
    return len(rows)
