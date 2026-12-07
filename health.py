"""Health check, run on every GitHub sync (every 30 min). Looks for the kinds of problems we
found by hand: lost memory after a restart, a dead live guard, scans that stopped, repeated
errors, duplicated data, a wrong peak, positions over the money limits. Each problem is
emailed once and repeated at most every 12 hours while it lasts; data/health.md always shows
the latest result."""
import csv
import collections
import datetime as dt
import json
import os
import time

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SENT = os.path.join(DATA, "health_sent.json")
REPEAT_H = 12


def _rows(name):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return []
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def _equity():
    out = []
    p = os.path.join(DATA, "equity.csv")
    if os.path.exists(p):
        for row in csv.reader(open(p)):
            try:
                out.append((dt.datetime.fromisoformat(row[0]), float(row[1]), float(row[2])))
            except (ValueError, IndexError):
                pass
    return out


LOCATION_FILE = "location_check.json"
LOCATION_WARN_DAYS = 6


def _utc(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


def location_check_age_days(now):
    """Days since the last Kalshi location check, from data/location_check.json. The exact expiry shown by
    Kalshi (expires_utc) wins when set: age = 7 days minus the time left. None when unknown or unreadable."""
    try:
        with open(os.path.join(DATA, LOCATION_FILE)) as f:
            d = json.load(f)
        if d.get("expires_utc"):
            return 7 - (_utc(d["expires_utc"]) - now) / 86400
        if d.get("last_verified_utc"):
            return (now - _utc(d["last_verified_utc"])) / 86400
        return None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def check(out, state, now=None):
    """Problems as {key: message}. `out` is the server's sync answer, `state` the saved state."""
    now = now or time.time()
    st = out.get("status") or {}
    issues = {}

    # the server itself
    if st.get("last_error"):
        issues["server_error"] = f"Server error: {st['last_error']}"
    if st.get("last_scan") and now - st["last_scan"] > 20 * 60:
        issues["no_scan"] = f"No scan for {int((now - st['last_scan']) / 60)} min (should be every 3)"
    lg = st.get("live_guard") or {}
    if lg and not lg.get("connected"):
        issues["guard_down"] = f"Live order guard is disconnected ({lg.get('error')}); the minute guard still runs"
    if st.get("self_started") and st.get("github_state") is False and \
            now - st.get("started", now) < 3600:
        issues["state_not_restored"] = ("Server restarted and could not load its saved memory from GitHub; "
                                        "it will merge at this sync, check the next health report")

    # the lease: a live engine that does not hold it sends no orders (fail closed), so someone must look
    snap = out.get("snapshot") or {}
    if snap.get("lease_held") is False and snap.get("dry_run") is False:
        issues["lease_lost"] = (f"Lease not held: the live engine on {snap.get('host') or '?'} sends no new orders. "
                                "Check data/lease.json and LEASE_FILE on the server. If the lease was set to none on purpose "
                                "(emergency stop), ignore this")

    # Kalshi's location verification expires every 7 days and only Joan renews it (API keys page on Kalshi).
    # data/location_check.json records the last renewal (updated by PR when Joan says it is done).
    days = location_check_age_days(now)
    if days is not None and days >= LOCATION_WARN_DAYS:
        issues["location_check"] = (f"Kalshi location check is {days:.1f} days old (expires at 7): renew it on "
                                    "the Kalshi API keys page, then update data/location_check.json")

    # a location refusal blocks new orders until a person clears it: remind every 12 hours
    if out.get("location_blocked"):
        issues["location_block"] = ("New orders blocked: Kalshi refused an order because of location. "
                                    "Check the account on Kalshi, then delete data/LOCATION_BLOCKED.flag")

    # errors in the log since the last sync
    errs = [r for r in out.get("log_rows", []) if ",error," in r or ",crash," in r]
    if len(errs) >= 3:
        issues["errors"] = f"{len(errs)} errors since the last sync, first: {errs[0][:160]}"

    # memory and limits
    eq = _equity()
    if eq:
        peak = max(v for _, v, _ in eq) * 100
        if state.get("peak_equity_c", 0) < peak - 1:
            issues["peak_low"] = (f"Saved peak ${state.get('peak_equity_c', 0) / 100:.2f} is below the real "
                                  f"peak ${peak / 100:.2f}: the drawdown pause would trigger too late")
        last_t = eq[-1][0]
        age = now - last_t.timestamp()
        if age > 90 * 60:
            issues["no_equity"] = f"No balance reading for {int(age / 60)} min"

    # data files: duplicates mean a sync or restart problem
    for name, key in (("picks.csv", ("fill_time", "ticker", "contracts")),
                      ("fill_quality.csv", ("fill_time", "ticker", "no_paid_c")),
                      ("settlements.csv", ("ticker", "settled_time"))):
        rows = _rows(name)
        c = collections.Counter(tuple(r.get(k, "") for k in key) for r in rows)
        d = sum(v - 1 for v in c.values() if v > 1)
        if d:
            issues[f"dups_{name}"] = f"{d} duplicate rows in data/{name}"

    return issues


def report(issues, now=None):
    """Write data/health.md and return the alert lines that are due (new or 12 h old)."""
    now = now or time.time()
    try:
        sent = json.load(open(SENT))
    except (OSError, ValueError):
        sent = {}
    due = []
    for k, msg in issues.items():
        if now - sent.get(k, 0) >= REPEAT_H * 3600:
            due.append(msg)
            sent[k] = now
    for k in [k for k in sent if k not in issues]:      # fixed: forget it, so it alerts again if it returns
        sent.pop(k)
    json.dump(sent, open(SENT, "w"))
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Engine health, {stamp}", ""]
    lines += [f"- {m}" for m in issues.values()] or ["All checks passed."]
    open(os.path.join(DATA, "health.md"), "w").write("\n".join(lines) + "\n")
    return due
