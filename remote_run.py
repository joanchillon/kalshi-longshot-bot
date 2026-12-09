"""
Called by GitHub Actions every hour. The Render server trades on its own;
this syncs with it: sends the saved state, DRY_RUN and losing series, and
saves everything it did since the last sync into data/ (committed to the repo).

Needs env vars ENGINE_URL (e.g. https://kapp-engine-xxxx.onrender.com) and RUN_TOKEN.
"""

import json
import os
import sys
import time

import requests

import endpoints
URL = endpoints.env("ENGINE_URL", "URL").rstrip("/")
TOKEN = os.environ["RUN_TOKEN"]
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(DATA, exist_ok=True)

STATE = os.path.join(DATA, "state.json")
PAUSE = os.path.join(DATA, "PAUSED.flag")
LOCATION = os.path.join(DATA, "LOCATION_BLOCKED.flag")
LOG = os.path.join(DATA, "engine_log.csv")
EQUITY = os.path.join(DATA, "equity.csv")
HEADER = "time,action,ticker,no_price_c,count,cost_usd,net_return,note"
ALERT_FILE = os.environ.get("ALERT_FILE", "")
# Critical alerts (money at risk, or something only Joan can do) also go to data/critical_alert.md. The sync
# commits it and .github/workflows/critical-alert.yml opens an issue that mentions Joan: that issue is written
# by GitHub Actions, so the mention emails him. The outbox issues are written with Joan's own token, and
# GitHub never notifies anyone of their own mentions. Only on Oracle (the sync unit sets OUTBOX), or where
# CRITICAL_ALERT_FILE is set, so tests and local runs never write it.
CRITICAL_FILE = os.environ.get("CRITICAL_ALERT_FILE") or \
    (os.path.join(DATA, "critical_alert.md") if os.environ.get("OUTBOX") else "")
MENTION = "@joanchillon"
# Pauses that only Joan can lift, orders blocked, a loss sizing cannot explain, an order with no clear answer.
CRITICAL_ACTIONS = ("PAUSE", "DAY_STOP", "TAILS_STOP", "RULE_KX1", "EDGE_STOP", "LOCATION_BLOCK",
                    "ORDER_UNCERTAIN", "STATE_UNREADABLE")
# Health lines that mean the same: orders blocked, the engine stopped scanning, the lease lost,
# or the Kalshi location check about to expire (only Joan can renew it).
CRITICAL_HEALTH = ("New orders blocked", "No scan for", "Lease not held", "Kalshi location check")
_critical_this_run = False

# log actions worth an email right away
ALERT_ACTIONS = {
    "DAY_STOP": "Daily loss limit hit: no new picks until tomorrow",
    "micro_block": "K-MICRO test budget refused a micro order or could not trust its ledger (no micro orders go out; the rest of the engine is unaffected). Check the note and micro_ledger.jsonl in ENGINE_DATA_DIR",
    "PAUSE": "Drawdown limit hit: engine PAUSED until you delete data/PAUSED.flag",
    "crash": "The engine crashed during a scan",
    "self_start": "The server restarted and started without GitHub (normal after a deploy)",
    "stop_loss": "Stop loss sold a pick",
    "STORM": "Severe weather warning: the engine stopped new weather picks in that city",
    "MARKET_SHOCK": "Big market move: picks keep running (nervous markets tested better), check in",
    "TAILS_STOP": "Weather tails brake: a rule decided in advance tripped, engine PAUSED (new entries only; monitoring and exits keep running). To resume: a PR that deletes data/PAUSED.flag and sets ack true for that rule in data/tails_brake.json",
    "TAILS_BRAKE_NODATA": "Weather tails brake could not read its data: it is NOT pausing (the daily stop and 30% drawdown still hold). Check data/settlements.csv and data/equity.csv",
    "RULE_KX1": "Rule K-X1: one market lost more than 2 x the 3% pick size, which correct sizing cannot do (sizing bug or duplicate orders): engine PAUSED (new entries only). To resume: a PR that deletes data/PAUSED.flag and sets ack true for that ticker in data/rules_state.json",
    "RULE_KD5": "Rule K-D5: no settlement for 36 h while markets have ended: the edge rules are blind. Check the engine and data/settlements.csv (warning only, nothing paused)",
    "RULE_KF2": "Rule K-F2: none of the last 50 weather tail orders got a fill: check prices, queue position and the API (warning only, nothing paused)",
    "RULES_NODATA": "The automatic rules could not read their data: they are NOT pausing (the daily stop and 30% drawdown still hold). Check the files named below",
    "EDGE_STOP": "Stop rule: 300+ picks under the current rules and still losing money, engine PAUSED. Delete data/PAUSED.flag (or run the workflow with resume) to restart",
    "FEES": "Kapp charged fees on our orders: the edge assumes free maker orders, check which markets",
    "RENDER_HOURS": "Render free hours running low: the engine now sleeps between syncs until next month",
    "HEALTH": "Health check found a problem (details in data/health.md)",
    "LOCATION_BLOCK": "Kalshi refused an order because of location: NEW ORDERS BLOCKED until you check Kalshi and delete data/LOCATION_BLOCKED.flag",
    "ORDER_UNCERTAIN": "A new order got no clear answer from Kalshi (timeout or 5xx; a 503 can mean its location check could not finish). Not resent; that market is held until any such order has expired",
    "STATE_UNREADABLE": "The engine's saved memory (state.json on the server) cannot be read: NO new orders (fail closed). A coordinated restart restores it from the repo copy",
    "risk_block": "The risk gate (K7) refused an order that broke a limit: nothing was sent. Check the note in data/engine_log.csv",
    "risk_gate_error": "The risk gate (K7) failed on an order: it was NOT sent (fails closed). A bug to fix",
    "ORDER_FORBIDDEN": "Kalshi refused an order with a 403 that is not a location refusal: that market is skipped for a day",
}

# Render's free plan gives 750 instance hours a month. One service awake all month
# uses at most 744, so this only bites if other free services share the account:
# then set RENDER_FREE_HOURS (repo variable) to 750 minus what they use.
FREE_HOURS = float(os.environ.get("RENDER_FREE_HOURS") or 740)


def append_new(path, fields, rows, key_fields=None):
    """Append only rows not already in the file: the server can resend rows after a restart,
    or (fill quality) measure the same fill again with a later price. key_fields = what makes
    a row the same row."""
    import csv as _csv
    kf = key_fields or fields
    seen = set()
    if os.path.exists(path):
        with open(path, newline="") as f:
            seen = {tuple(r.get(k, "") for k in kf) for r in _csv.DictReader(f)}
    fresh, mine = [], set()
    for r in rows:
        key = tuple(str(r.get(k, "")) for k in kf)
        if key not in seen and key not in mine:
            mine.add(key)
            fresh.append(r)
    import engine as kb2
    kb2.append_rows(path, fields, fresh)


ACK = os.path.join(DATA, "sync_ack.txt")


def read_ack():
    try:
        return open(ACK).read().strip()
    except OSError:
        return ""


def new_lines(path, rows):
    """Rows not already in the file (exact line match)."""
    if not rows or not os.path.exists(path):
        return rows
    have = set(open(path).read().splitlines())
    out, mine = [], set()
    for r in rows:
        if r not in have and r not in mine:
            mine.add(r); out.append(r)
    return out


def dedupe_file(path):
    import csv as _csv
    if not os.path.exists(path):
        return
    with open(path, newline="") as f:
        rd = _csv.DictReader(f)
        fields, rows = rd.fieldnames, list(rd)
    keep, seen = [], set()
    for r in rows:
        k = tuple(r.values())
        if k not in seen:
            seen.add(k)
            keep.append(r)
    if len(keep) != len(rows):
        with open(path, "w", newline="") as f:
            w = _csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(keep)


def equity_marks():
    """Peak equity and today's first reading, from the full equity history, so a server
    restart (which can lose the engine's memory) never resets the drawdown or daily limits."""
    import csv as _csv, datetime as _dt
    path = os.path.join(DATA, "equity.csv")
    if not os.path.exists(path):
        return {}
    from zoneinfo import ZoneInfo as _Z
    _et = _Z("America/New_York")
    day = _dt.datetime.now(_dt.timezone.utc).astimezone(_et).date().isoformat()
    peak, first, readings = 0, None, []
    with open(path) as f:
        for row in _csv.reader(f):
            try:
                t = _dt.datetime.fromisoformat(row[0])
                c = int(round(float(row[1]) * 100))
            except (ValueError, IndexError):
                continue
            if t.tzinfo is None:                     # a time without its zone can't be placed
                continue
            readings.append((t, row[0], c))
            peak = max(peak, c)
            if first is None and t.astimezone(_et).date().isoformat() == day:
                first = c
    # Suffix peaks (R3): each reading higher than every later one. The highest equity at or after
    # any time T is the first of these at or after T, so the server finds the drawdown peak since
    # DD_PEAK_SINCE without this script knowing that setting. A short list (it only falls).
    suffix, best = [], None
    for t, raw, c in sorted(readings, key=lambda r: r[0], reverse=True):
        if best is None or c > best:
            best = c
            suffix.append([raw, c])
    out = {"peak_equity_c": peak, "day": day, "suffix_peaks": suffix[::-1]}
    if first is not None:
        out["day_start_equity_c"] = first
    return out


EQUITY_V2 = os.path.join(DATA, "equity_v2.csv")
EQUITY_V2_HEADER = "time,equity_usd,cash_usd"


def write_equity_v2(rows):
    """The same balance rows as equity.csv, in a file with a header (tax records).
    equity.csv itself is raw data with no header and is never rewritten."""
    new = not os.path.exists(EQUITY_V2)
    rows = new_lines(EQUITY_V2, rows) if not new else rows
    if not rows:
        return
    with open(EQUITY_V2, "a") as f:
        if new:
            f.write(EQUITY_V2_HEADER + "\n")
        f.write("\n".join(rows) + "\n")


def render_hours():
    """(hours awake so far this month, hours left in the month), counted from the
    balance rows the engine writes every scan: each half hour with a row = awake."""
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + dt.timedelta(days=32)).replace(day=1)
    slots = set()
    if os.path.exists(EQUITY):
        with open(EQUITY) as f:
            for line in f:
                ts = line.split(",", 1)[0]
                if ts.startswith(start.strftime("%Y-%m")):
                    slots.add(ts[:13] + ("a" if ts[14:16] < "30" else "b"))
    return len(slots) / 2, (nxt - now).total_seconds() / 3600


# Stop rule, decided in advance: judge the rules live since JUDGE_FROM once there are
# STOP_AFTER_PICKS settled picks; if they are losing money overall, pause and email.
JUDGE_FROM = "2026-12-01T16:00"
STOP_AFTER_PICKS = 300


def tickers_bought_since(when):
    """Tickers the engine first bought at or after `when` (old-rules picks don't count)."""
    import csv
    first = {}
    if os.path.exists(LOG):
        with open(LOG) as f:
            for r in csv.DictReader(f):
                if r.get("action") == "buy_no" and r.get("ticker"):
                    first.setdefault(r["ticker"], r.get("time", ""))
    return {t for t, ts in first.items() if ts >= when}


def stop_rule():
    """(should_pause, n, profit_usd) for picks settled under the current rules."""
    path = os.path.join(DATA, "settlements.csv")
    if not os.path.exists(path):
        return False, 0, 0.0
    import csv
    new_tickers = tickers_bought_since(JUDGE_FROM)
    with open(path) as f:
        rows = [r for r in csv.DictReader(f) if r["ticker"] in new_tickers]
    profit = sum(int(r.get("profit_c") or 0) for r in rows) / 100
    return len(rows) >= STOP_AFTER_PICKS and profit < 0, len(rows), profit


def new_fees(rows_before):
    """Settled picks beyond the first rows_before that paid a fee."""
    path = os.path.join(DATA, "settlements.csv")
    if not os.path.exists(path):
        return []
    import csv
    with open(path) as f:
        rows = list(csv.DictReader(f))[rows_before:]
    return [r for r in rows if int(float(r.get("fee_c") or 0)) > 0]


def settled_count():
    path = os.path.join(DATA, "settlements.csv")
    if not os.path.exists(path):
        return 0
    with open(path) as f:
        return max(0, sum(1 for _ in f) - 1)


def keepalive_ok():
    used, left = render_hours()
    ok = used + left <= FREE_HOURS
    print(f"Render hours this month: {used:.1f} used, {left:.1f} left in month, "
          f"budget {FREE_HOURS:g}: keep awake = {ok}")
    return ok


def write_alerts(rows):
    """Collect alert worthy log lines into ALERT_FILE for the workflow to email."""
    if not ALERT_FILE:
        return
    found = {}
    errors = []
    for line in rows:
        parts = line.split(",", 2)
        if len(parts) < 2:
            continue
        action = parts[1]
        if action in ALERT_ACTIONS:
            found.setdefault(action, []).append(line)
        elif action == "error":
            errors.append(line)
    if len(errors) >= 3:
        found["errors"] = errors
    # a self start alone is routine; only mention it together with something else
    if set(found) == {"self_start"}:
        return
    if not found:
        return
    lines = []
    for action, items in found.items():
        title = ALERT_ACTIONS.get(action, f"{len(items)} order errors since the last sync")
        lines.append(f"### {title}")
        lines += [f"- `{i[:200]}`" for i in items[:10]]
        lines.append("")
    headline = next(ALERT_ACTIONS.get(a, "Repeated order errors") for a in found
                    if a != "self_start")
    with open(ALERT_FILE, "a") as f:          # append: fee alerts come after the log alerts
        f.write(headline + "\n" + "\n".join(lines) + "\n\n"
                "[Open the dashboard](https://docs.google.com/spreadsheets/d/"
                "1ppWXMCZufVL0BE4gPo-19POPrw5xgJvzltj7lSy3Slc/edit#gid=0)\n")
    write_critical(found, lines)


def critical_titles(found):
    """The alert titles that need Joan: critical actions, and critical health lines."""
    out = [ALERT_ACTIONS[a] for a in CRITICAL_ACTIONS if a in found]
    for line in found.get("HEALTH", []):
        note = line.split(",", 7)[-1]
        if note.startswith(CRITICAL_HEALTH):
            out.append(note)
    return out


def write_critical(found, lines):
    """First critical alert of a run replaces data/critical_alert.md (a new commit, so a new issue);
    later ones in the same run are appended. First line = issue title, the rest = body with the mention."""
    global _critical_this_run
    titles = critical_titles(found)
    if not CRITICAL_FILE or not titles:
        return
    body = "\n".join(lines) + "\n"
    if _critical_this_run:
        text = body
    else:
        stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
        text = (f"Kapp CRITICAL: {titles[0][:120]}\n"
                f"{MENTION} this needs you ({stamp}, written by the Oracle sync):\n\n"
                + "".join(f"- **{t}**\n" for t in titles) + "\n" + body)
    with open(CRITICAL_FILE, "a" if _critical_this_run else "w") as f:
        f.write(text)
    _critical_this_run = True


def wake():
    """Free Render servers sleep; the first request can take about a minute."""
    for attempt in range(12):
        try:
            if requests.get(URL, timeout=30).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(10)
    sys.exit("Render server did not wake up.")


def main():
    wake()
    state = {}
    if os.path.exists(STATE):
        with open(STATE) as f:
            state = json.load(f)
    dry = os.environ.get("DRY_RUN", "true").strip().lower() not in ("false", "0", "no")
    import edges
    blocked = sorted(edges.blocked_series(os.path.join(DATA, "settlements.csv"),
                                          state.get("series_cat")))
    type_stats = edges.type_stats(os.path.join(DATA, "settlements.csv"), state.get("series_cat"))
    engine_tickers = set()
    if os.path.exists(LOG):
        import csv
        with open(LOG) as f:
            for row in csv.DictReader(f):
                if row.get("action") == "buy_no":
                    engine_tickers.add(row["ticker"])
    stop, n_judged, judged_profit = stop_rule()
    print(f"Stop rule: {n_judged} picks since {JUDGE_FROM}, profit ${judged_profit:+.2f}, pause = {stop}")
    stop_new = stop and not os.path.exists(PAUSE)
    pause_rows = []                        # pauses decided here: alerted BEFORE the sync request
    if stop_new:
        open(PAUSE, "w").write("stop rule")
        pause_rows.append(f"{time.strftime('%Y-%m-%dT%H:%M:%S')},EDGE_STOP,,,,,,"
                          f"{n_judged} picks; ${judged_profit:+.2f}")
    try:                                   # tails brake + automatic rules (K-R1): may pause before the engine is told
        import rules_sync
        brake = rules_sync.run(DATA)
    except Exception as e:                 # never let it break the sync
        brake = {"summary": f"Automatic rules failed: {e}", "alert_rows": []}
    print(brake["summary"])
    pause_rows += brake["alert_rows"]
    # The flag and the brake's "tripped" record are already saved, and the next sync will not
    # decide again: if the request below fails, this run's alert is the only one. kalshi-sync.sh
    # hands ALERT_FILE to the outbox even when this script fails, so write it now.
    write_alerts(pause_rows)
    before = settled_count()
    payload = {"state": state, "paused": os.path.exists(PAUSE), "dry_run": dry,
               "location_blocked": os.path.exists(LOCATION),
               "equity_marks": equity_marks(),
               "blocked": blocked, "type_stats": type_stats, "engine_tickers": sorted(engine_tickers),
               "keepalive": keepalive_ok(), "ack": read_ack()}

    r = requests.post(f"{URL}/sync", json=payload, timeout=120,
                      headers={"Authorization": f"Bearer {TOKEN}"})
    if r.status_code != 200:
        sys.exit(f"Run failed: {r.status_code} {r.text[:300]}")
    out = r.json()

    print("Dry run:" if out["dry_run"] else "LIVE:", "error:", out["error"])
    month = time.strftime("%Y-%m")
    already = os.path.exists(LOG) and any(",RENDER_HOURS," in l and l.startswith(month) for l in open(LOG))
    if not payload["keepalive"] and not already:          # email once a month, not every sync
        out["log_rows"].append(f"{time.strftime('%Y-%m-%dT%H:%M:%S')},RENDER_HOURS,,,,,,"
                               f"sleeping between syncs to stay under {FREE_HOURS:g} free hours")
    write_alerts(out["log_rows"])
    out["log_rows"] += pause_rows              # into the log too (already alerted above, not again)
    for row in out["log_rows"]:
        print(row)

    out["log_rows"] = new_lines(LOG, out["log_rows"])          # a resent batch adds nothing twice
    out["equity_rows"] = new_lines(EQUITY, out["equity_rows"])
    if out["log_rows"]:
        new = not os.path.exists(LOG)
        with open(LOG, "a") as f:
            if new:
                f.write(HEADER + "\n")
            f.write("\n".join(out["log_rows"]) + "\n")
    if out["equity_rows"]:
        with open(EQUITY, "a") as f:
            f.write("\n".join(out["equity_rows"]) + "\n")
        write_equity_v2(out["equity_rows"])
    with open(STATE, "w") as f:
        json.dump(out["state"], f)
    if out.get("snapshot"):                                 # positions, resting orders and state digest
        with open(os.path.join(DATA, "engine_snapshot.json"), "w") as f:   # at this sync (Oracle move check)
            json.dump(out["snapshot"], f, indent=1)
    if out["paused"]:
        open(PAUSE, "w").write("paused")
    elif os.path.exists(PAUSE):
        os.remove(PAUSE)
    if out.get("location_blocked"):
        if not os.path.exists(LOCATION):
            open(LOCATION, "w").write("location block reported by the engine\n")
    elif os.path.exists(LOCATION) and "location_blocked" in out:
        os.remove(LOCATION)
    print("Server status:", out.get("status"))
    try:
        import health
        issues = health.check(out, out.get("state") or {})
        due = health.report(issues)
        print("Health:", issues or "all checks passed")
        if due:
            stamp = time.strftime('%Y-%m-%dT%H:%M:%S')
            write_alerts([f"{stamp},HEALTH,,,,,,{m.replace(',', ';')}" for m in due])
    except Exception as e:
        print("health check:", e)
    if out.get("settlements"):
        import engine as kb
        added = kb.merge_settlements(os.path.join(DATA, "settlements.csv"), out["settlements"])
        print(f"Saved {added} newly settled picks.")
        fees = new_fees(before)
        if fees:
            write_alerts([f"{time.strftime('%Y-%m-%dT%H:%M:%S')},FEES,{r['ticker']},,,,,fee {r.get('fee_c')}c"
                          for r in fees])
    import engine as kb2
    append_new(os.path.join(DATA, "fill_quality.csv"), kb2.FILL_FIELDS, out.get("fill_rows") or [],
               key_fields=["fill_time", "ticker", "no_paid_c"])
    append_new(os.path.join(DATA, "fills.csv"), kb2.ALL_FILL_FIELDS, out.get("all_fill_rows") or [],
               key_fields=["trade_id"])        # one row per trade, whatever format it is resent in
    for name, fields, key in (("pick_features.csv", kb2.FEATURE_FIELDS, "feature_rows"),
                              ("picks.csv", kb2.PICK_FIELDS, "pick_rows"),
                              ("certain_no.csv", kb2.CERTAIN_FIELDS, "certain_rows"),
                              ("order_outcomes.csv", kb2.ORDERS_FIELDS, "order_rows"),
                              ("metar.csv", kb2.METAR_FIELDS, "metar_rows"),
                              ("predictions.csv", kb2.PRED_FIELDS, "pred_rows"),
                              ("order_books.csv", kb2.BOOK_FIELDS, "book_rows"),
                              ("queue_positions.csv", kb2.QUEUE_FIELDS, "queue_rows"),
                              ("order_arms.csv", kb2.ARMS_FIELDS, "arm_rows"),
                              ("shadow_late_favorites.csv", kb2.SHADOW_LF_FIELDS, "shadow_lf_rows"),
                              ("certain_no_v2.csv", kb2.CERTAIN_V2_FIELDS, "certain_v2_rows"),
                              ("picks_v2.csv", kb2.PICKS_V2_FIELDS, "pick_v2_rows"),
                              ("book_flags.csv", kb2.BOOK_FLAGS_FIELDS, "book_flag_rows")):
        append_new(os.path.join(DATA, name), fields, out.get(key) or [])
    (append_new if out.get("resent") else kb2.append_rows)(os.path.join(DATA, "scan_log.csv"), kb2.SCANLOG_FIELDS, out.get("scan_rows") or [])
    try:                                   # how good are the engine's own estimates? (data/scorecard.md)
        import scorecard
        scorecard.run(DATA)
        import team_stats
        team_stats.run(DATA)
    except Exception as e:
        print("scorecard:", e)
    try:                                   # our own NWS forecast archive, every 6 hours
        import forecast_log
        print("NWS forecasts logged:", forecast_log.run(DATA))
    except Exception as e:
        print("forecast log:", e)
    try:                                   # our own GFS + ECMWF ensemble archive, every 6 hours
        import ensemble_log
        print("Ensemble forecasts logged:", ensemble_log.run(DATA))
    except Exception as e:
        print("ensemble log:", e)
    try:                                   # the Picks tab of the Google Sheet imports this file
        import subprocess
        rows = json.loads(subprocess.run([sys.executable, os.path.join(os.path.dirname(DATA), "picks_sheet.py")],
                                         capture_output=True, text=True, check=True).stdout)
        import csv as _csv
        with open(os.path.join(DATA, "picks_sheet.csv"), "w", newline="") as f:
            _csv.writer(f).writerows(rows)
    except Exception as e:
        print("picks sheet:", e)
    try:                                   # charts and headline numbers for the Info tab
        subprocess.run([sys.executable, os.path.join(os.path.dirname(DATA), "info_data.py")], check=True)
    except Exception as e:
        print("info data:", e)
    (append_new if out.get("resent") else kb2.append_rows)(os.path.join(DATA, "clv.csv"), kb2.CLV_FIELDS, out.get("clv_rows") or [])
    if out.get("batch_id"):                # last: only once every row of the batch is written,
        with open(ACK, "w") as f:          # so a failed run never confirms half a batch
            f.write(out["batch_id"])       # (the server frees the batch once it reads this back)
    if out["scan"]:
        with open(os.path.join(DATA, "last_scan.json"), "w") as f:
            json.dump(out["scan"], f, indent=2)
    if out["error"]:
        print("Last engine error on the server:", out["error"])


if __name__ == "__main__":
    main()
