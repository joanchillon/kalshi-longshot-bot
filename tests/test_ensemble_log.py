import os, sys, tempfile, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ensemble_log, edges

d = tempfile.mkdtemp()
def get(params):
    daily = {"time": ["2026-12-03", "2026-12-04", "2026-12-05"]}
    for model, n in (("ncep_gefs025", 31), ("ecmwf_ifs025", 51)):
        for api in ("temperature_2m_max", "temperature_2m_min"):
            daily[f"{api}_{model}"] = [50, 51, 52]
            for m in range(1, n):
                daily[f"{api}_member{m:02d}_{model}"] = [50 + m % 5, None if m == 1 else 51, 52]
    return {"daily": daily}

n = ensemble_log.run(d, get=get, now=1_000_000)
assert n == len(edges.HIGH_SERIES) * 2 * 2 * 3, n
rows = list(csv.DictReader(open(os.path.join(d, "ensemble_forecasts.csv"))))
g = [r for r in rows if r["model"] == "gfs" and r["var"] == "high" and r["day"] == "2026-12-03"][0]
assert g["n"] == "31" and len(g["members"].split(";")) == 31, g["n"]
e = [r for r in rows if r["model"] == "ecmwf" and r["day"] == "2026-12-04"][0]
assert e["n"] == "50", e["n"]          # missing member value skipped
assert ensemble_log.run(d, get=get, now=1_000_000 + 3600) == 0
assert ensemble_log.run(d, get=get, now=1_000_000 + 7 * 3600) == n
print("ensemble log ok")
# service down: stops after 2 failures and retries next sync
d2 = tempfile.mkdtemp()
def bad(params): raise OSError("timeout")
assert ensemble_log.run(d2, get=bad, now=1_000_000) == 0
assert ensemble_log.run(d2, get=get, now=1_000_000 + 1800) == n
print("ensemble retry ok")
