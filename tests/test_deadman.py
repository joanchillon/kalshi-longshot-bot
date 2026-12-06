"""K2 second layer: tools/deadman_check.py logic (offline, no network)."""
import os, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import deadman_check as d

now = datetime(2026, 12, 6, 21, 0, 0, tzinfo=timezone.utc)
iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
commit = lambda msg, t: {"commit": {"message": msg, "committer": {"date": iso(t)}}}
snap = lambda age_min, host="oracle-kapp-main", lease=True: {"time": iso(now - timedelta(minutes=age_min)),
                                                            "host": host, "lease_held": lease}

# newest "engine run" commit wins, other commits are skipped, commit date is what counts
commits = [commit("Fix something (#20)", now - timedelta(minutes=5)),
           commit("engine run 2026-12-06T20:30Z", now - timedelta(minutes=30)),
           commit("engine run 2026-12-06T20:00Z", now - timedelta(minutes=60))]
assert d.last_sync_time(commits) == now - timedelta(minutes=30)
assert d.last_sync_time([commit("Merge pull request", now)]) is None
assert d.last_sync_time([]) is None
assert d.parse_time("not a time") is None and d.parse_time(None) is None

# healthy at 30 min, and just inside the limit at 89
assert d.check(now, now - timedelta(minutes=30), snap(30)) == []
assert d.check(now, now - timedelta(minutes=89), snap(89)) == []
# 91 min: both the commit and the snapshot are too old
p = d.check(now, now - timedelta(minutes=91), snap(91))
assert len(p) == 2 and "91 min old" in p[0] and "snapshot is 91 min old" in p[1], p
# no engine run commit at all
assert any("no 'engine run' commit" in x for x in d.check(now, None, snap(10)))
# snapshot from another host, lease not held, missing snapshot, missing time
assert any("host" in x for x in d.check(now, now, snap(10, host="render")))
assert any("lease_held" in x for x in d.check(now, now, snap(10, lease=False)))
assert any("lease_held" in x for x in d.check(now, now, {"time": iso(now), "host": "oracle-kapp-main"}))
assert d.check(now, now, None) == ["data/engine_snapshot.json is missing or unreadable"]
assert any("no readable time" in x for x in d.check(now, now, {"host": "oracle-kapp-main", "lease_held": True}))

# one issue only: open once, no duplicate, remind after 6 h, close on recovery
bad = ["x"]
assert d.issue_action(bad, None, now) == "open"
fresh = {"number": 1, "title": d.TITLE, "updated_at": iso(now - timedelta(hours=1))}
stale = {"number": 1, "title": d.TITLE, "updated_at": iso(now - timedelta(hours=6))}
assert d.issue_action(bad, fresh, now) is None
assert d.issue_action(bad, stale, now) == "remind"
assert d.issue_action([], fresh, now) == "close"
assert d.issue_action([], None, now) is None
assert d.is_test({"title": d.TEST_TITLE}) and not d.is_test({"title": d.TITLE}) and not d.is_test(None)
assert d.TEST_TITLE.startswith(d.PREFIX) and d.TITLE.startswith(d.PREFIX)
assert "TEST" in d.issue_body(bad, test=True) and "TEST" not in d.issue_body(bad)

# the CLI refuses to touch issues without a token, before any network call
os.environ.pop("GITHUB_TOKEN", None)
assert d.main(["--issues"]) == 2
print("All dead man checks passed.")
