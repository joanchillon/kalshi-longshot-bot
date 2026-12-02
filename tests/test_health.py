import os, sys, time, json, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import health
d = tempfile.mkdtemp()
health.DATA, health.SENT = d, os.path.join(d, "health_sent.json")
now = time.time()
open(os.path.join(d, "equity.csv"), "w").write("2026-12-02T10:00:00+00:00,248.65,40\n2026-12-02T15:00:00+00:00,234.03,45\n")
open(os.path.join(d, "bets.csv"), "w").write("fill_time,ticker,contracts,no_price_c,cost_usd\nA,X,1,90,0.9\nA,X,1,90,0.9\n")
out = {"status": {"last_error": None, "last_scan": now - 30 * 60, "live_guard": {"connected": False, "error": "x"}},
       "log_rows": ["t,error,a", "t,error,b", "t,crash,c"]}
issues = health.check(out, {"peak_equity_c": 23403}, now=now)
for k in ("no_scan", "guard_down", "errors", "peak_low", "dups_bets.csv"):
    assert k in issues, (k, issues)
due = health.report(issues, now=now)
assert len(due) == len(issues)
assert health.report(issues, now=now + 3600) == []                 # not again within 12 h
assert len(health.report(issues, now=now + 13 * 3600)) == len(issues)
assert health.report({}, now=now + 14 * 3600) == [] and "All checks passed" in open(os.path.join(d, "health.md")).read()
ok = health.check({"status": {"last_scan": now - 60, "live_guard": {"connected": True}}, "log_rows": []},
                  {"peak_equity_c": 24865}, now=time.mktime((2026, 12, 2, 15, 30, 0, 0, 0, 0)) - time.timezone)
assert "peak_low" not in ok and "guard_down" not in ok, ok
print("All health checks passed.")
