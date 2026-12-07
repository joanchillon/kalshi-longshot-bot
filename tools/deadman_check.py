"""K2 second layer: read-only check that the Oracle engine still syncs to this repo.

The main dead man check is the healthchecks.io heartbeat sent by deploy/oracle/bin/kalshi-sync.sh.
This script looks at the repo itself:
  1. the age of the newest "engine run" commit on main (commit date),
  2. data/engine_snapshot.json at that sync: written by the engine, so its time must be fresh,
     its host must be the production host and lease_held must be true.
It never touches Kalshi, Oracle or any secret.

  python tools/deadman_check.py                 report only; exit 1 if something is wrong
  python tools/deadman_check.py --issues        also open or close one "dead man" issue (needs GITHUB_TOKEN)
  python tools/deadman_check.py --simulate-age-min 120 --issues   test the alert path (issue marked TEST)
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = "joanchillon/kalshi-longshot-bot"
HOST = "oracle-kapp-main"
MAX_AGE_MIN = 90
TITLE = "Kapp dead man: no engine sync"
TEST_TITLE = "Kapp dead man TEST: no engine sync (simulated, no action needed)"
PREFIX = "Kapp dead man"
REMIND_HOURS = 6
API = "https://api.github.com"


def parse_time(s):
    """GitHub and snapshot times ('2026-12-06T20:00:26Z') as aware UTC datetimes; None if missing or bad."""
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def last_sync_time(commits):
    """Commit date of the newest commit whose message starts with 'engine run'. commits: API list, newest first."""
    for c in commits:
        msg = (c.get("commit") or {}).get("message") or ""
        if msg.startswith("engine run"):
            return parse_time(((c.get("commit") or {}).get("committer") or {}).get("date"))
    return None


def check(now, last_sync, snapshot, max_age_min=MAX_AGE_MIN, host=HOST):
    """List of problems in plain words; empty means healthy."""
    limit = timedelta(minutes=max_age_min)
    problems = []
    if last_sync is None:
        problems.append("no 'engine run' commit found on main in the last 100 commits")
    elif now - last_sync > limit:
        problems.append(f"last 'engine run' commit is {int((now - last_sync).total_seconds() // 60)} min old "
                        f"({last_sync:%Y-%m-%d %H:%M} UTC), limit {max_age_min} min")
    if not isinstance(snapshot, dict):
        problems.append("data/engine_snapshot.json is missing or unreadable")
        return problems
    t = parse_time(snapshot.get("time"))
    if t is None:
        problems.append("engine snapshot has no readable time")
    elif now - t > limit:
        problems.append(f"engine snapshot is {int((now - t).total_seconds() // 60)} min old "
                        f"({t:%Y-%m-%d %H:%M} UTC), limit {max_age_min} min")
    if snapshot.get("host") != host:
        problems.append(f"engine snapshot host is {snapshot.get('host')!r}, expected {host!r}")
    if snapshot.get("lease_held") is not True:
        problems.append(f"engine snapshot lease_held is {snapshot.get('lease_held')!r}, expected true")
    return problems


def is_test(issue):
    return bool(issue) and issue.get("title", "").startswith(TEST_TITLE)


def issue_action(problems, open_issue, now):
    """What to do with the single dead man issue: 'open', 'remind', 'close' or None.
    open_issue: None or {'number', 'title', 'updated_at'} of the open dead man issue.
    A normal run closes any open TEST issue first and then calls this with open_issue=None."""
    if problems:
        if open_issue is None:
            return "open"
        updated = parse_time(open_issue.get("updated_at"))
        if updated is None or now - updated >= timedelta(hours=REMIND_HOURS):
            return "remind"
        return None
    return "close" if open_issue is not None else None


def issue_body(problems, test=False):
    # the mention emails Joan (this issue is written by GitHub Actions, not by his own token): no sync is critical
    lines = ["@joanchillon this needs you. The outside check (K2, second layer) found a problem with the Kalshi "
             "engine syncs on Oracle:", ""]
    lines += [f"- {p}" for p in problems]
    lines += ["", "The main heartbeat alert comes from healthchecks.io; this issue is the repo side check.",
              "What to do: see RUNBOOK_EMERGENCIA (stop first if in doubt), then check kalshi-engine and "
              "kalshi-sync.timer through Cloud Shell. This issue closes itself when syncs are back."]
    if test:                         # a test never emails Joan: no mention (his decision, Dec 7 2026)
        lines = ["**TEST: simulated age, nothing is wrong.** It closes itself on the next normal run.", ""] + \
            [x.replace("@joanchillon this needs you. ", "") for x in lines]
    return "\n".join(lines)


# --- GitHub I/O (kept out of the logic above so tests need no network) ---

def gh(path, token=None, method="GET", data=None, raw=False):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Accept", "application/vnd.github.raw" if raw else "application/vnd.github+json")
    req.add_header("User-Agent", "kapp-deadman")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, body, timeout=30) as r:
        out = r.read()
    if raw:
        return out
    return json.loads(out) if out else None


def find_open_issue(repo, token):
    for i in gh(f"/repos/{repo}/issues?state=open&per_page=100", token) or []:
        if "pull_request" not in i and i.get("title", "").startswith(PREFIX):
            return i
    return None


def close_issue(repo, token, number, comment):
    gh(f"/repos/{repo}/issues/{number}/comments", token, "POST", {"body": comment})
    gh(f"/repos/{repo}/issues/{number}", token, "PATCH", {"state": "closed", "state_reason": "completed"})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", REPO))
    ap.add_argument("--max-age-min", type=int, default=MAX_AGE_MIN)
    ap.add_argument("--simulate-age-min", type=int, default=0,
                    help="pretend the last sync and snapshot are this many minutes old (alert path test)")
    ap.add_argument("--issues", action="store_true", help="open, remind or close the dead man issue")
    a = ap.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or None
    if a.issues and not token:
        print("--issues needs GITHUB_TOKEN"); return 2

    now = datetime.now(timezone.utc)
    commits = gh(f"/repos/{a.repo}/commits?sha=main&per_page=100", token)
    try:
        snapshot = json.loads(gh(f"/repos/{a.repo}/contents/data/engine_snapshot.json?ref=main", token, raw=True))
    except Exception as e:                                # missing or unreadable counts as a problem
        print(f"snapshot read failed: {e}")
        snapshot = None
    last = last_sync_time(commits)
    test = a.simulate_age_min > 0
    if test:                                              # shift "now" so both ages look old
        now = now + timedelta(minutes=a.simulate_age_min)
    problems = check(now, last, snapshot, a.max_age_min)

    print(f"last engine run commit: {last:%Y-%m-%d %H:%M} UTC" if last else "last engine run commit: none")
    print("OK: syncs are fresh" if not problems else "PROBLEM:\n- " + "\n- ".join(problems))

    if a.issues:
        open_issue = find_open_issue(a.repo, token)
        if open_issue is not None and is_test(open_issue) and not test:   # a normal run ends any test
            close_issue(a.repo, token, open_issue["number"], "Test over: closed by the next normal run.")
            open_issue = None
        act = issue_action(problems, open_issue, datetime.now(timezone.utc))
        print(f"issue action: {act or 'none'}")
        if act == "open":
            gh(f"/repos/{a.repo}/issues", token, "POST",
               {"title": TEST_TITLE if test else TITLE, "body": issue_body(problems, test)})
        elif act == "remind":
            gh(f"/repos/{a.repo}/issues/{open_issue['number']}/comments", token, "POST",
               {"body": "Still failing:\n- " + "\n- ".join(problems)})
        elif act == "close":
            close_issue(a.repo, token, open_issue["number"],
                        f"Recovered: syncs are fresh again ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC).")
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                                # the check itself broke (API down, bad token): exit 3
        print(f"dead man check could not run: {type(e).__name__}: {e}")
        sys.exit(3)
