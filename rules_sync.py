"""Automatic rules evaluated in the sync (K-R1; catalog by the Validator, REGLAS_AUTOMATICAS.md). Runs in
remote_run.py every 30 min, before the engine is told whether it is paused, so it deploys without an
engine restart. It can only pause or warn: it never deletes data/PAUSED.flag and never sets "ack".

  K-E (weather tails)  the tails brake, tails_brake.py, run unchanged (rules a to d, its own state file)
  K-X1  one ticker first bought at or after RULES_FROM loses more than 2 x the pick size in force when
        it was bought (PICK_FRAC_SINCE, 3% today) of the equity at that time: PAUSE everything. Impossible with correct sizing, so it means a sizing
        bug or duplicate orders. Trips once per ticker; a ticker the tails brake already paused for
        (its rule a) is not reported twice.
  K-D5  no new row in settlements.csv for NO_SETTLE_H hours while a position's market ended more than
        OVERDUE_H hours ago: WARN (the K-E rules are blind without settlements). At most every 24 h.
  K-F2  none of the last FILL_N weather tail orders got a fill: WARN (a price, queue or API fault; with
        the live fill rate this almost never happens by chance). At most every 24 h.

RULES_FROM is the start of tails only (Dec 5 2026 19:45, = engine.DD_PEAK_SINCE). Before it, middles
used a 9% pick, so K-X1 would wrongly trip on Dec 5 losses of about $19.
Unreadable data never pauses: it warns (at most every 12 h) and the other limits still hold.
State: data/rules_state.json (what tripped or warned, with "ack" for Joan on K-X1 trips).
"""
import csv
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import tails_brake

RULES_FROM = "2026-12-05T19:45"     # tails only from here (engine.DD_PEAK_SINCE); move it only with Joan
KX1_MULT = 2                        # K-X1: 2 x the pick size in force when the ticker was first bought
# pick size (share of equity) in force from each date on; a future change is ADDED here with its date,
# so it never re-judges tickers bought before it (Validator, Dec 7 2026)
PICK_FRAC_SINCE = (("2026-12-05T19:45", 0.03),)
BIG_LOSS_FRAC = KX1_MULT * PICK_FRAC_SINCE[0][1]   # 0.06 today, the tails brake's rule a limit
NO_SETTLE_H = 36                    # K-D5
OVERDUE_H = 36                      # K-D5: a market counts as overdue 36 h after its day ended (UTC);
                                    # weather settles ~14-18 h after the close and Kalshi can be late
FILL_N = 100                        # K-F2: no fill at all in the last 100 tail orders (Validator, Dec 7)
ORDER_LIFE_S = 35 * 60              # an order is judged once it has expired (30 min, plus a margin)
WARN_REPEAT_S = 24 * 3600
NODATA_REPEAT_S = 12 * 3600

STATE_NAME = "rules_state.json"
PAUSE_NAME = "PAUSED.flag"
MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
                                      "OCT", "NOV", "DEC"), 1)}
DATE_RE = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})")


def _ts(s):
    """Seconds since the epoch for the engine's time formats (with or without Z or an offset)."""
    d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def first_buys(log_path):
    """{ticker: time of the engine's first buy_no}, and the buy_no rows in order."""
    first, buys = {}, []
    with open(log_path, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("action") == "buy_no" and r.get("ticker"):
                first.setdefault(r["ticker"], r.get("time", ""))
                buys.append(r)
    return first, buys


def big_losses(settle_path, first, since):
    """[(ticker, loss_c, settled)] for tickers first bought at or after `since`."""
    out = []
    with open(settle_path, newline="") as f:
        reader = csv.DictReader(f)
        need = {"settled_time", "ticker", "profit_c"}
        if not need <= set(reader.fieldnames or []):
            raise ValueError(f"settlements.csv lacks {sorted(need - set(reader.fieldnames or []))}")
        for r in reader:
            t = r["ticker"]
            if t in first and first[t] >= since and float(r["profit_c"]) < 0:
                out.append((t, -int(float(r["profit_c"])), r["settled_time"]))
    return out


def pick_frac_at(when):
    """The pick size in force at `when` (engine time string), from PICK_FRAC_SINCE."""
    frac = PICK_FRAC_SINCE[0][1]
    for since, f in PICK_FRAC_SINCE:
        if when >= since:
            frac = f
    return frac


def equity_curve(equity_path):
    """[(seconds, equity_c)] from equity.csv (time,equity_usd,cash_usd), oldest first. Raises if empty."""
    out = []
    with open(equity_path) as f:
        for line in f:
            parts = line.strip().split(",")
            try:
                out.append((_ts(parts[0]), int(round(float(parts[1]) * 100))))
            except (IndexError, ValueError):
                continue                    # header or a broken line
    if not out:
        raise ValueError("no equity reading in equity.csv")
    out.sort()
    return out


def equity_at(curve, t):
    """Equity (cents) at time t: the last reading at or before t, else the first one after it."""
    before = [e for s, e in curve if s <= t]
    return before[-1] if before else curve[0][1]


def last_settlement(settle_path):
    """Seconds since the epoch of the newest row in settlements.csv, or None when it has no rows."""
    newest = None
    with open(settle_path, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("settled_time"):
                t = _ts(r["settled_time"])
                newest = t if newest is None or t > newest else newest
    return newest


def market_day_end(ticker):
    """End (UTC) of the day in the ticker (e.g. KXHIGHNY-26DEC06-B40.5 -> Dec 7 00:00), or None."""
    m = DATE_RE.search(ticker)
    if not m or m.group(2) not in MONTHS:
        return None
    try:
        day = datetime(2000 + int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)), tzinfo=timezone.utc)
    except ValueError:
        return None
    return (day + timedelta(days=1)).timestamp()


def overdue_positions(snapshot_path, now):
    with open(snapshot_path) as f:
        snap = json.load(f)
    out = []
    for item in snap.get("positions") or []:
        t = item[0] if isinstance(item, (list, tuple)) else str(item)
        end = market_day_end(t)
        if end is not None and now - end > OVERDUE_H * 3600:
            out.append(t)
    return sorted(out)


def tail_orders(buys, since, prefixes, mid_c, now):
    """Weather tail buy_no orders since `since` that have expired (judged), oldest first."""
    out = []
    for r in buys:
        if r.get("time", "") < since or not r["ticker"].startswith(tuple(prefixes)):
            continue
        try:
            price = float(r.get("no_price_c") or 0)
            placed = _ts(r["time"])
        except ValueError:
            continue
        if price > 100 - mid_c and now - placed >= ORDER_LIFE_S:
            out.append((r["ticker"], placed))
    return out


def fills_by_ticker(picks_path):
    out = {}
    with open(picks_path, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("ticker") and r.get("fill_time"):
                out.setdefault(r["ticker"], []).append(_ts(r["fill_time"]))
    return out


def filled(order, fills):
    t, placed = order
    return any(0 <= f - placed <= ORDER_LIFE_S for f in fills.get(t, []))


def load_state(path):
    try:
        with open(path) as f:
            s = json.load(f)
        if isinstance(s, dict):
            s.setdefault("tripped", [])
            s.setdefault("warned", {})
            return s
    except (OSError, ValueError):
        pass
    return {"tripped": [], "warned": {}}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)                 # the state file only; the pause flag is never touched here


def _due(state, key, now, every):
    return now - float(state["warned"].get(key, 0) or 0) >= every


def run(data_dir, prefixes=None, mid_c=None, now=None):
    """Run the tails brake and the K-R1 rules. Returns {"summary": str, "alert_rows": [log lines]}.
    Never raises."""
    now = time.time() if now is None else now
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
    try:
        brake = tails_brake.run(data_dir, prefixes=prefixes, mid_c=mid_c, now=now)
    except Exception as e:                                           # it never raises; belt and braces
        brake = {"summary": f"Tails brake failed: {e}", "alert_rows": []}
    rows, notes = list(brake["alert_rows"]), [brake["summary"]]
    state_path = os.path.join(data_dir, STATE_NAME)
    state = load_state(state_path)
    changed = False

    def nodata(rule, e):
        nonlocal changed
        msg = f"{rule}: {type(e).__name__}: {e}".replace(",", ";")[:150]
        notes.append(f"{rule}: no data")
        if _due(state, "nodata_" + rule, now, NODATA_REPEAT_S):
            state["warned"]["nodata_" + rule] = now
            changed = True
            rows.append(f"{stamp},RULES_NODATA,,,,,,{msg}")

    try:
        if prefixes is None or mid_c is None:
            import edges
            import rules
            prefixes = rules.WEATHER_PREFIXES if prefixes is None else prefixes
            mid_c = edges.WEATHER_MID_C if mid_c is None else mid_c
        first, buys = first_buys(os.path.join(data_dir, "engine_log.csv"))
    except Exception as e:
        nodata("engine_log", e)
        first = buys = None

    # K-X1: a loss no correct pick size can produce -> pause everything
    trips = []
    if first is not None:
        try:
            curve = equity_curve(os.path.join(data_dir, "equity.csv"))
            brake_state = tails_brake.load_state(os.path.join(data_dir, tails_brake.STATE_NAME))
            done = {e.get("ticker") for e in state["tripped"] if e.get("rule") == "K-X1"}
            done |= {e.get("ticker") for e in brake_state.get("tripped", []) if e.get("rule") == "a"}
            n_checked = 0
            for t, loss, settled in big_losses(os.path.join(data_dir, "settlements.csv"), first, RULES_FROM):
                n_checked += 1
                frac = pick_frac_at(first[t])
                limit = KX1_MULT * frac * equity_at(curve, _ts(first[t]))   # as in force when it was bought
                if loss > limit and t not in done:
                    done.add(t)
                    trips.append({"rule": "K-X1", "ticker": t, "loss": round(loss / 100, 2),
                                  "limit": round(limit / 100, 2), "pick_frac": frac, "bought": first[t],
                                  "settled": settled, "at": stamp, "ack": False})
            notes.append(f"K-X1: {n_checked} losses checked, trips = {len(trips)}")
        except Exception as e:
            nodata("K-X1", e)
    if trips:
        pause = os.path.join(data_dir, PAUSE_NAME)
        if not os.path.exists(pause):                                # create only; never delete
            with open(pause, "w") as f:
                f.write(f"paused by rule K-X1 {stamp}: {', '.join(t['ticker'] for t in trips)}\n")
        state["tripped"].extend(trips)
        changed = True
        rows += [f"{stamp},RULE_KX1,{t['ticker']},,,,,ticker lost ${t['loss']:.2f} (limit ${t['limit']:.2f}"
                 f" = 2 x the {t['pick_frac']:.0%} pick on the equity when bought); to resume: PR deleting data/PAUSED.flag and setting ack true for"
                 f" this ticker in data/{STATE_NAME}" for t in trips]

    # K-D5: settlements stopped while markets have ended -> warn
    try:
        newest = last_settlement(os.path.join(data_dir, "settlements.csv"))
        late = overdue_positions(os.path.join(data_dir, "engine_snapshot.json"), now)
        quiet_h = (now - newest) / 3600 if newest else float("inf")
        if quiet_h >= NO_SETTLE_H and late and _due(state, "K-D5", now, WARN_REPEAT_S):
            state["warned"]["K-D5"] = now
            changed = True
            rows.append(f"{stamp},RULE_KD5,{late[0]},,,,,no settlement for {quiet_h:.0f} h while {len(late)}"
                        f" markets ended over {OVERDUE_H} h ago (e.g. {' '.join(late[:3])}); the edge rules are blind")
        notes.append(f"K-D5: last settlement {quiet_h:.1f} h ago, {len(late)} overdue")
    except Exception as e:
        nodata("K-D5", e)

    # K-F2: the last 100 tail orders all expired without a fill -> warn
    if buys is not None:
        try:
            orders = tail_orders(buys, RULES_FROM, prefixes, mid_c, now)[-FILL_N:]
            fills = fills_by_ticker(os.path.join(data_dir, "picks.csv"))
            n_filled = sum(filled(o, fills) for o in orders)
            if len(orders) == FILL_N and n_filled == 0 and _due(state, "K-F2", now, WARN_REPEAT_S):
                state["warned"]["K-F2"] = now
                changed = True
                rows.append(f"{stamp},RULE_KF2,,,,,,none of the last {FILL_N} weather tail orders got a fill"
                            f" (live rate about 13%): check prices; queue position and the API")
            notes.append(f"K-F2: {n_filled} filled of the last {len(orders)} tail orders")
        except Exception as e:
            nodata("K-F2", e)

    if changed:
        try:
            save_state(state_path, state)
        except Exception as e:            # run() never raises: a lost state file only repeats a warning
            notes.append(f"rules state not saved: {e}")
    return {"summary": "; ".join(notes), "alert_rows": rows}
