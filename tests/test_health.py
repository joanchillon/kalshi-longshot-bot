import os, sys, time, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import health
d = tempfile.mkdtemp()
health.DATA, health.SENT = d, os.path.join(d, "health_sent.json")
now = time.time()
open(os.path.join(d, "equity.csv"), "w").write("2026-12-02T10:00:00+00:00,248.65,40\n2026-12-02T15:00:00+00:00,234.03,45\n")
open(os.path.join(d, "picks.csv"), "w").write("fill_time,ticker,contracts,no_price_c,cost_usd\nA,X,1,90,0.9\nA,X,1,90,0.9\n")
out = {"status": {"last_error": None, "last_scan": now - 30 * 60, "live_guard": {"connected": False, "error": "x"}},
       "log_rows": ["t,error,a", "t,error,b", "t,crash,c"]}
issues = health.check(out, {"peak_equity_c": 23403}, now=now)
for k in ("no_scan", "guard_down", "errors", "peak_low", "dups_picks.csv"):
    assert k in issues, (k, issues)
due = health.report(issues, now=now)
assert len(due) == len(issues)
assert health.report(issues, now=now + 3600) == []                 # not again within 12 h
assert len(health.report(issues, now=now + 13 * 3600)) == len(issues)
assert health.report({}, now=now + 14 * 3600) == [] and "All checks passed" in open(os.path.join(d, "health.md")).read()
ok = health.check({"status": {"last_scan": now - 60, "live_guard": {"connected": True}}, "log_rows": []},
                  {"peak_equity_c": 24865}, now=time.mktime((2026, 12, 2, 15, 30, 0, 0, 0, 0)) - time.timezone)
assert "peak_low" not in ok and "guard_down" not in ok, ok
# lease lost on a live engine: alert; in dry run or with no snapshot: nothing
live = {"status": {"last_scan": now - 60, "live_guard": {"connected": True}}, "log_rows": []}
lost = health.check(dict(live, snapshot={"host": "oracle-kapp-main", "lease_held": False, "dry_run": False}), {}, now=now)
assert lost["lease_lost"].startswith("Lease not held") and "oracle-kapp-main" in lost["lease_lost"], lost
assert "lease_lost" not in health.check(dict(live, snapshot={"lease_held": False, "dry_run": True}), {}, now=now)
assert "lease_lost" not in health.check(dict(live, snapshot={"lease_held": True, "dry_run": False}), {}, now=now)
assert "lease_lost" not in health.check(live, {}, now=now)

# Kalshi location check: unknown or missing file = no alert; 6 days or more = alert
import json, datetime as dt
loc = os.path.join(d, health.LOCATION_FILE)
assert "location_check" not in health.check(live, {}, now=now)
json.dump({"last_verified_utc": None}, open(loc, "w"))
assert "location_check" not in health.check(live, {}, now=now)
iso = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
json.dump({"last_verified_utc": iso(now - 5.9 * 86400)}, open(loc, "w"))
assert "location_check" not in health.check(live, {}, now=now)
json.dump({"last_verified_utc": iso(now - 6.2 * 86400)}, open(loc, "w"))
assert health.check(live, {}, now=now)["location_check"].startswith("Kalshi location check is 6.2 days old")
# the exact expiry wins: 23 h left = 6.04 days old, alert; 25 h left = no alert
json.dump({"last_verified_utc": iso(now - 1 * 86400), "expires_utc": iso(now + 23 * 3600)}, open(loc, "w"))
assert health.check(live, {}, now=now)["location_check"].startswith("Kalshi location check is 6.0 days old")
json.dump({"last_verified_utc": iso(now - 6.5 * 86400), "expires_utc": iso(now + 25 * 3600)}, open(loc, "w"))
assert "location_check" not in health.check(live, {}, now=now)
open(loc, "w").write("not json")
assert "location_check" not in health.check(live, {}, now=now)
print("All health checks passed.")
