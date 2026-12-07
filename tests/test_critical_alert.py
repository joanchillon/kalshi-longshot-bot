"""Critical alerts: data/critical_alert.md gets the mention only for alerts that need Joan, is replaced by
the first critical alert of a run and appended by later ones, is never written without CRITICAL_ALERT_FILE
or OUTBOX, and the workflow that turns it into an issue runs only on that file."""
import os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for k in ("CRITICAL_ALERT_FILE", "OUTBOX"):
    os.environ.pop(k, None)
os.environ.setdefault("RUN_TOKEN", "test-only"); os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:9")
import remote_run as rr  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "tools"))
import deadman_check as dc  # noqa: E402

assert rr.CRITICAL_FILE == "", "tests and local runs never write the critical file"
for a in rr.CRITICAL_ACTIONS:
    assert a in rr.ALERT_ACTIONS, a
for a in ("STORM", "MARKET_SHOCK", "RULE_KD5", "RULE_KF2", "FEES", "ORDER_FORBIDDEN", "self_start", "crash"):
    assert a not in rr.CRITICAL_ACTIONS, a

d = tempfile.mkdtemp()
rr.ALERT_FILE = os.path.join(d, "alert.md")
rr.CRITICAL_FILE = os.path.join(d, "critical_alert.md")


def fresh():
    rr._critical_this_run = False
    for p in (rr.ALERT_FILE, rr.CRITICAL_FILE):
        if os.path.exists(p):
            os.remove(p)


def crit():
    return open(rr.CRITICAL_FILE).read() if os.path.exists(rr.CRITICAL_FILE) else ""


T = "2026-12-07T10:00:00"
# not critical: an issue as today, no critical file, no mention
fresh()
rr.write_alerts([f"{T},STORM,KXHIGHNY-1,,,,,warning", f"{T},RULE_KF2,,,,,,no fills"])
assert os.path.exists(rr.ALERT_FILE) and crit() == ""
rr.write_alerts([f"{T},HEALTH,,,,,,Live order guard is disconnected (x); the minute guard still runs"])
assert crit() == ""

# critical: title line, mention, the reason in bold, the details
fresh()
rr.write_alerts([f"{T},RULE_KX1,KXFOO-1,,,,,ticker lost $9.00", f"{T},STORM,KXHIGHNY-1,,,,,warning"])
c = crit()
assert c.startswith("Kapp CRITICAL: Rule K-X1"), c
assert c.splitlines()[1].startswith(rr.MENTION + " this needs you"), c
assert "- **" + rr.ALERT_ACTIONS["RULE_KX1"] + "**" in c and "ticker lost $9.00" in c
assert "Severe weather" in c                          # the rest of the alert stays in the body
# a later critical alert in the same run is appended (one title, one mention)
rr.write_alerts([f"{T},HEALTH,,,,,,New orders blocked: Kalshi refused an order because of location."])
c2 = crit()
assert c2.startswith(c) and c2.count(rr.MENTION) == 1 and "New orders blocked" in c2[len(c):]
# the next run replaces the file, so the sync commits a change and the workflow opens a new issue
fresh()
rr.write_alerts([f"{T},HEALTH,,,,,,No scan for 25 min (should be every 3)"])
assert crit().startswith("Kapp CRITICAL: No scan for 25 min"), crit()
for note in ("Lease not held: the live engine on oracle-kapp-main sends no new orders.",
             "Kalshi location check is 6.2 days old (expires at 7): renew it"):
    fresh()
    rr.write_alerts([f"{T},HEALTH,,,,,,{note}"])
    assert crit().startswith("Kapp CRITICAL: " + note[:20]), note
for a in rr.CRITICAL_ACTIONS:
    fresh()
    rr.write_alerts([f"{T},{a},KXFOO-1,,,,,x"])
    assert crit().startswith("Kapp CRITICAL: "), a

# Oracle: the sync unit sets OUTBOX, so the default path is the repo's data folder
os.environ["OUTBOX"] = "/var/spool/kapp/kalshi"
import importlib  # noqa: E402
rr2 = importlib.reload(rr)
assert rr2.CRITICAL_FILE == os.path.join(rr2.DATA, "critical_alert.md")
os.environ.pop("OUTBOX")

# the dead man issue (written by Actions) mentions Joan, the test one too
assert dc.issue_body(["no sync"]).startswith("@joanchillon") and "@joanchillon" not in dc.issue_body(["x"], test=True)

# the workflow: only that file on main, issues write, nothing else, no expressions inside run:
wf = open(os.path.join(ROOT, ".github", "workflows", "critical-alert.yml"), encoding="utf-8").read()
assert 'paths: ["data/critical_alert.md"]' in wf and "branches: [main]" in wf
assert "issues: write" in wf and "contents: read" in wf and "contents: write" not in wf
assert "persist-credentials: false" in wf and "schedule:" not in wf and "workflow_dispatch:" in wf
assert "@joanchillon TEST" in wf                         # the hand run is a test issue that also mentions Joan
run_block = wf.split("run: |", 1)[1]
assert "${{" not in run_block and "github.event" not in run_block
print("All critical alert checks passed.")
