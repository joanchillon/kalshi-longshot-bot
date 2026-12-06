"""Weather tails brake: rules decided in advance (Validator, Dec 6 2026; approved by Joan) that PAUSE
new entries when settled weather tails go wrong. Runs in the sync (remote_run.py), every 30 min,
before the engine is told whether it is paused, so no engine restart is needed to deploy it.

It can only pause. It never deletes data/PAUSED.flag and never sets "ack": resuming is always Joan's
call, by PR: delete data/PAUSED.flag and set "ack": true on the tripped rule in data/tails_brake.json.

Rules, over the engine's weather tails first bought at or after TAILS_FROM, in settlement order
(a loss is profit_c < 0 in settlements.csv, fees and partial settlements included):
  a  one ticker loses more than BIG_LOSS_FRAC (2 x 3%) of the current equity
  b  the tails' total P&L is below -$35 (CUM_LOSS_C)
  c  4 or more losses among the first 50 tails
  d  9 or more losses among the first 100 tails, and from then on in the last 100
(b, c and d recalibrated by the Validator and approved by Joan on Dec 6 2026, before any trip:
watched continuously, 3-in-50 and 6-in-100 would have paused by mistake in about 19% and 67% of
normal 3 month runs; b moved from -$12 to -$35 in line with the Validator's K-E3)
Each rule trips once for the same facts: a again only for another ticker; b and d again only after
Joan's ack and a new loss; c never again. Missing or unreadable data never pauses: it alerts
(at most every 12 h) and the other limits (daily stop, 30% drawdown, 300 pick stop rule) still hold.
"""
import csv
import json
import os
import time

TAILS_FROM = "2026-12-01T16:00"     # same start as remote_run.JUDGE_FROM; move it only with Joan
BIG_LOSS_FRAC = 0.06                # rule a: 2 x the 3% pick size; fixed on purpose, not tied to SIZE_MAX
CUM_LOSS_C = 3500                   # rule b: below -$35 (Validator, K-E3; was -$12, before that "below $0")
FIRST_N, FIRST_LOSSES = 50, 4       # rule c (was 3: ~19% false pauses in 3 months)
WINDOW_N, WINDOW_LOSSES = 100, 9    # rule d (was 6: ~67% false pauses in 3 months)
NODATA_REPEAT_S = 12 * 3600

STATE_NAME = "tails_brake.json"
PAUSE_NAME = "PAUSED.flag"


def first_buys(log_path):
    """{ticker: time of the engine's first buy_no}."""
    first = {}
    with open(log_path, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("action") == "buy_no" and r.get("ticker"):
                first.setdefault(r["ticker"], r.get("time", ""))
    return first


def is_tail(ticker, cost_c, no_count, prefixes, mid_c):
    """A weather tail: weather series, NO paid on average above 100 - mid_c (today 70c)."""
    return (ticker.startswith(tuple(prefixes)) and no_count > 0
            and cost_c / no_count > 100 - mid_c)


def tail_rows(settle_path, log_path, since, prefixes, mid_c):
    """Settled weather tails the engine first bought at or after `since`, oldest settlement first.
    Raises on a missing or unreadable file (the caller turns that into a no data alert)."""
    first = first_buys(log_path)
    out = []
    with open(settle_path, newline="") as f:
        reader = csv.DictReader(f)
        need = {"settled_time", "ticker", "no_count", "cost_c", "profit_c"}
        if not need <= set(reader.fieldnames or []):
            raise ValueError(f"settlements.csv lacks {sorted(need - set(reader.fieldnames or []))}")
        for r in reader:
            t = r["ticker"]
            if first.get(t, "") < since or t not in first:
                continue
            cost, n = float(r["cost_c"]), float(r["no_count"])
            if is_tail(t, cost, n, prefixes, mid_c):
                out.append({"ticker": t, "settled": r["settled_time"], "profit_c": int(float(r["profit_c"]))})
    out.sort(key=lambda r: r["settled"])
    return out


def last_equity_c(equity_path):
    """Equity in cents from the last row of equity.csv (time,equity_usd,cash_usd), or None."""
    last = None
    with open(equity_path) as f:
        for line in f:
            if line.strip():
                last = line
    try:
        return int(round(float(last.split(",")[1]) * 100))
    except (AttributeError, IndexError, ValueError):
        return None


def _latest(state, rule):
    hits = [e for e in state.get("tripped", []) if e.get("rule") == rule]
    return hits[-1] if hits else None


def evaluate(rows, state, equity_c, now_iso):
    """New trips (list of dicts) for these rows, given what already tripped. Pure."""
    losses = [r for r in rows if r["profit_c"] < 0]
    last_loss = losses[-1]["settled"] if losses else ""
    pnl = sum(r["profit_c"] for r in rows)
    base = {"at": now_iso, "n": len(rows), "pnl": round(pnl / 100, 2), "ack": False}
    trips = []

    if equity_c:                                                      # a
        limit = BIG_LOSS_FRAC * equity_c
        done = {e.get("ticker") for e in state.get("tripped", []) if e.get("rule") == "a"}
        for r in rows:
            if -r["profit_c"] > limit and r["ticker"] not in done:
                done.add(r["ticker"])
                trips.append(dict(base, rule="a", ticker=r["ticker"], loss=round(r["profit_c"] / 100, 2),
                                  limit=round(limit / 100, 2)))

    def again(rule):                                                   # b and d: once, then after ack + new loss
        prev = _latest(state, rule)
        return prev is None or (prev.get("ack") is True and last_loss > prev.get("last_loss", ""))

    if pnl < -CUM_LOSS_C and again("b"):                               # b
        trips.append(dict(base, rule="b", last_loss=last_loss))
    first = rows[:FIRST_N]                                             # c
    if sum(r["profit_c"] < 0 for r in first) >= FIRST_LOSSES and _latest(state, "c") is None:
        trips.append(dict(base, rule="c", losses=sum(r["profit_c"] < 0 for r in first), of=len(first)))
    window = rows[-WINDOW_N:]                                          # d
    w_losses = sum(r["profit_c"] < 0 for r in window)
    if w_losses >= WINDOW_LOSSES and again("d"):
        trips.append(dict(base, rule="d", losses=w_losses, of=len(window), last_loss=last_loss))
    return trips


def describe(t):
    """One line, no commas (it goes into a CSV log row)."""
    what = {"a": f"one tail {t.get('ticker')} lost ${-t.get('loss', 0):.2f} (limit ${t.get('limit', 0):.2f})",
            "b": f"tails total ${t['pnl']:+.2f} is below -${CUM_LOSS_C / 100:.0f}",
            "c": f"{t.get('losses')} losses in the first {t.get('of')} tails (limit {FIRST_LOSSES})",
            "d": f"{t.get('losses')} losses in the last {t.get('of')} tails (limit {WINDOW_LOSSES})"}[t["rule"]]
    return (f"rule {t['rule']}: {what}; {t['n']} tails settled since {TAILS_FROM}; "
            f"to resume: PR deleting data/PAUSED.flag and setting ack true for this rule in data/{STATE_NAME}")


def load_state(path):
    try:
        with open(path) as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {"tripped": []}
    except (OSError, ValueError):
        return {"tripped": []}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)                 # the state file only; the pause flag is never touched here


def run(data_dir, prefixes=None, mid_c=None, now=None):
    """Evaluate, pause if a rule trips, and return {"summary": str, "alert_rows": [log lines]}.
    Never raises."""
    now = time.time() if now is None else now
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
    state_path = os.path.join(data_dir, STATE_NAME)
    state = load_state(state_path)
    state.setdefault("tripped", [])
    try:
        if prefixes is None or mid_c is None:
            import edges
            import rules
            prefixes = rules.WEATHER_PREFIXES if prefixes is None else prefixes
            mid_c = edges.WEATHER_MID_C if mid_c is None else mid_c
        rows = tail_rows(os.path.join(data_dir, "settlements.csv"), os.path.join(data_dir, "engine_log.csv"),
                         TAILS_FROM, prefixes, mid_c)
        equity_c = last_equity_c(os.path.join(data_dir, "equity.csv"))
        if not equity_c:
            raise ValueError("no equity reading in equity.csv")
    except Exception as e:                                            # no data: alert, never pause
        msg = f"{type(e).__name__}: {e}".replace(",", ";")[:150]
        rows_out = []
        if now - float(state.get("nodata_alerted", 0) or 0) >= NODATA_REPEAT_S:
            state["nodata_alerted"] = now
            save_state(state_path, state)
            rows_out = [f"{stamp},TAILS_BRAKE_NODATA,,,,,,{msg}"]
        return {"summary": f"Tails brake: no data ({msg}); not pausing", "alert_rows": rows_out}

    trips = evaluate(rows, state, equity_c, stamp)
    losses = sum(r["profit_c"] < 0 for r in rows)
    pnl = sum(r["profit_c"] for r in rows) / 100
    summary = f"Tails brake: {len(rows)} tails, pnl ${pnl:+.2f}, {losses} losses, trips = {len(trips)}"
    if not trips:
        return {"summary": summary, "alert_rows": []}
    pause = os.path.join(data_dir, PAUSE_NAME)
    if not os.path.exists(pause):                                     # create only; never delete
        with open(pause, "w") as f:
            f.write(f"paused by the tails brake {stamp}: rule {', '.join(t['rule'] for t in trips)}\n")
    state["tripped"].extend(trips)
    save_state(state_path, state)
    return {"summary": summary,
            "alert_rows": [f"{stamp},TAILS_STOP,{t.get('ticker', '')},,,,,{describe(t)}" for t in trips]}
