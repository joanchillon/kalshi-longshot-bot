import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""K2b: open picks plus resting orders on markets of one date can lose at most MAX_PER_SETTLE_DATE
(7.5%) of equity, checked order by order. Resting orders count, filled positions count, a cancelled
order frees its date, other dates are not touched, and the K7 gate sees the same cap.
Run:  python tests/test_k2b_date_cap.py"""
import csv, datetime as dt, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_e2e.py"), encoding="utf-8").read()
g = {"__file__": os.path.join(HERE, "test_e2e.py"), "__name__": "e2e_setup"}
exec(compile(src[:src.index("ex_addon = set()")], "test_e2e_setup", "exec"), g)   # same fake exchange and setup
kb, Exchange, DAY = g["kb"], g["Exchange"], g["DAY"]
risk = kb.risk

import re
assert re.search(r"^MAX_PER_SETTLE_DATE = 0\.075 ", open(kb.__file__, encoding="utf-8").read(), re.M), "the value Joan approved on Dec 7 2026"
kb.MAX_PER_SETTLE_DATE = 0.075          # the e2e setup above turns the cap off for its own checks

# 1. settle_date_risk: positions by market_exposure, resting orders by full cost, no date -> left out
d1, d2 = dt.date(2026, 12, 9), dt.date(2026, 12, 10)
pos = [{"ticker": "KXHIGHNY-26DEC09-B40.5", "market_exposure_dollars": "1.50", "position_fp": "-2"},
       {"ticker": "KXSOMETHING", "market_exposure_dollars": "9.00", "position_fp": "-9"}]
rest = [{"ticker": "KXHIGHCHI-26DEC09-B30.5", "remaining_count": 3, "no_price": 97},
        {"ticker": "KXHIGHMIA-26DEC10-B80.5", "remaining_count": 2, "no_price": 96}]
got = kb.settle_date_risk(pos, rest)
assert got == {d1: 150 + 291, d2: 192}, got
assert kb.ticker_date(None) is None
print("PASS settle_date_risk counts positions and resting orders per date")

# 2. the K7 gate: same cap, sees commits and releases on the order's date only
lim = kb.risk_limits()
assert lim["max_per_settle_date"] == kb.MAX_PER_SETTLE_DATE
ctx = risk.ScanContext(cash=100_000, equity=10_000, exposure=0, resting_cost=0, dd_peak=10_000,
                       day_start=10_000, positions=[], limits=lim, date_risk={d1: 500})
body = {"ticker": "KXHIGHNY-26DEC09-B40.5", "side": "ask", "price": "0.03", "count": "2"}
kw = dict(now=time.time(), dry_run=False, paused=False, location_blocked=False, reducing=False)
assert not risk.reasons(body, ctx, cost_c=250, date=d1, **kw)            # 500 + 250 = 750 = cap
why = risk.reasons(body, ctx, cost_c=251, date=d1, **kw)
assert why and "date 2026-12-09" in why[0], why
assert not risk.reasons(body, ctx, cost_c=251, date=d2, **kw)            # other date: room
assert not risk.reasons(body, ctx, cost_c=251, date=None, **kw)          # no date: not capped
ctx.commit(200, "entry", d1)
assert risk.reasons(body, ctx, cost_c=51, date=d1, **kw)
ctx.release(200, d1)
assert not risk.reasons(body, ctx, cost_c=250, date=d1, **kw)
print("PASS K7 gate applies the date cap with commits and releases")


def day_risk(ex):
    return (sum(c for t, (q, c) in ex.pos.items() if DAY in t)
            + sum(o["no_price"] * o["remaining_count"] for o in ex.orders.values() if DAY in o["ticker"]))


def equity(ex):
    return ex.cash + ex.value()


def log_rows(action):
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE, newline="") as f:
        return [r for r in csv.reader(f) if len(r) > 1 and r[1] == action]


# 3. whole scan: the weather date never goes past 7.5% of equity, and the skip is logged
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
cap = kb.MAX_PER_SETTLE_DATE * equity(ex)
assert 0 < day_risk(ex) <= cap, (day_risk(ex), cap)
assert any(o["ticker"].startswith("KXGOVT") for o in ex.orders.values()), "other dates still get picks"
skips = log_rows("date_cap")
assert skips and all(DAY in r[2] for r in skips), skips
assert not log_rows("would_risk_block"), log_rows("would_risk_block")   # gate and scan agree
print(f"PASS scan: {day_risk(ex)}c on {DAY} of a {cap:.0f}c cap, {len(skips)} picks skipped")

# 4. resting orders count: the next scan adds nothing on that date and logs each skip once an hour
before = day_risk(ex)
n = len(skips)
kb.run_once(ex)
assert day_risk(ex) <= cap and day_risk(ex) <= before + 1, (day_risk(ex), before)
assert len(log_rows("date_cap")) == n, "a skipped pick is logged once an hour, not every scan"
print("PASS resting orders count toward the date cap")

# 5. filled positions count too
ex.fill_all()
kb.run_once(ex)
assert day_risk(ex) <= kb.MAX_PER_SETTLE_DATE * equity(ex) + 1, day_risk(ex)
print("PASS filled positions count toward the date cap")
print("All K2b date cap checks passed.")
