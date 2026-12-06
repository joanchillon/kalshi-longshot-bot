import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import datetime as dt
import edges

# A high cached just before local midnight must not be served as the new day's high.
# (Seen live: at 00:03 EST on Dec 6 the log called Dec 6 brackets "certain NO" using Dec 5 highs.)
series = "KXHIGHNY"
state = {}
calls = []
now = dt.datetime.now(dt.timezone.utc)

def get(url, params):
    calls.append(1)
    return [{"obsTime": int(now.timestamp()) - 60, "temp": 10.0}]   # 50F, a reading from today

h1 = edges.high_so_far(series, state, get=get)
assert h1 == 50.0 and len(calls) == 1, (h1, calls)
assert edges.high_so_far(series, state, get=get) == 50.0 and len(calls) == 1   # fresh cache reused

# pretend the cached value came from yesterday (same age, earlier local day)
icao = edges.STATION_ICAO["NY"]
state["metar"][icao] = {"t": time.time(), "high": 73.0, "day0": "2000-01-01T05:00:00+00:00"}
h2 = edges.high_so_far(series, state, get=get)
assert h2 == 50.0 and len(calls) == 2, (h2, calls)

# old cache entries without a day stamp are refetched, not trusted
state["metar"][icao] = {"t": time.time(), "high": 73.0}
assert edges.high_so_far(series, state, get=get) == 50.0 and len(calls) == 3
print("All METAR day rollover checks passed.")
