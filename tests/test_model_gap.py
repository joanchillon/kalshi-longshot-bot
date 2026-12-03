import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import edges

day = dt.date(2026, 12, 2)
def fake(high):
    def get(url, params):
        assert "api.open-meteo.com" in url
        t0 = dt.datetime(2026, 12, 1)
        times = [(t0 + dt.timedelta(hours=i)).isoformat(timespec="minutes") for i in range(96)]
        return {"hourly": {"time": times, "temperature_2m": [high - 10 + (i % 24 == 21) * 10 for i in range(96)]}}
    return get
st = {}
# forecast 57F, bracket 56-57 (B56.5 -> 56.0 to 57.0): model chance about 10%, market 53c -> gap about 43
g = edges.model_gap("KXHIGHTMIN", "KXHIGHTMIN-26DEC02-B56.5", day, 53, st, fake(57))
assert g is not None and 35 < g < 50, g
# bracket right on the forecast with the market at 15c: gap negative, no boost
g2 = edges.model_gap("KXHIGHTMIN", "KXHIGHTMIN-26DEC02-B57.5", day, 5, {}, fake(57.5))
assert g2 < 0, g2
# T markets and unknown series: no gap
assert edges.model_gap("KXHIGHTMIN", "KXHIGHTMIN-26DEC02-T60", day, 50, {}, fake(57)) is None
assert edges.model_gap("KXFOO", "KXFOO-26DEC02-B56.5", day, 50, {}, fake(57)) is None
# cached: no second fetch within the hour
calls = []
def counting(url, params):
    calls.append(1); return fake(57)(url, params)
st2 = {}
edges.model_gap("KXHIGHTMIN", "KXHIGHTMIN-26DEC02-B56.5", day, 53, st2, counting)
edges.model_gap("KXHIGHTMIN", "KXHIGHTMIN-26DEC02-B50.5", day, 53, st2, counting)
assert len(calls) == 1
print("model gap ok")
# low temperature series: daily minimum, mapped to the city's station
def fake_low(low):
    def get(url, params):
        t0 = dt.datetime(2026, 12, 1)
        times = [(t0 + dt.timedelta(hours=i)).isoformat(timespec="minutes") for i in range(96)]
        return {"hourly": {"time": times, "temperature_2m": [low + 10 - (i % 24 == 11) * 10 for i in range(96)]}}
    return get
assert edges.temp_station("KXLOWTNYC") == edges.HIGH_SERIES["KXHIGHNY"][:3]
gl = edges.model_gap("KXLOWTNYC", "KXLOWTNYC-26DEC02-B40.5", day, 55, {}, fake_low(40.5))
assert gl is not None and 35 < gl < 50, gl
print("low model gap ok")
