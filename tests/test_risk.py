"""K7 risk gate (risk.py): one check per limit, just under and just over; reduce-only exemption;
fail closed without a fresh scan context; the shared cost formula. Offline, no engine import.
Run:  python tests/test_risk.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import risk  # noqa: E402

LIMITS = {"drawdown_pause": 0.30, "daily_loss": 0.15, "max_at_risk": 0.70, "cash_reserve": 0.03,
          "max_new_orders": 10, "max_order_frac": 0.135}
NOW = 1_000_000.0


def ctx(**kw):
    base = dict(cash=10000, equity=10000, exposure=0, resting_cost=0, dd_peak=10000, day_start=10000,
                positions=[], limits=dict(LIMITS), created=NOW)
    base.update(kw)
    return risk.ScanContext(**base)


def why(c, cost=100, **kw):
    args = dict(cost_c=cost, now=NOW, dry_run=False, paused=False, location_blocked=False, reducing=False)
    args.update(kw)
    return risk.reasons({"ticker": "X"}, c, **args)


ok = lambda r: r == []
has = lambda r, word: any(word in x for x in r)

# healthy order passes
assert ok(why(ctx()))

# 1. DRY_RUN blocks everything, reduce-only included
assert has(why(ctx(), dry_run=True), "DRY_RUN") and has(why(ctx(), dry_run=True, reducing=True), "DRY_RUN")
# 2. pause flag
assert has(why(ctx(), paused=True), "PAUSED")
# 3. location flag
assert has(why(ctx(), location_blocked=True), "LOCATION")
# 4. drawdown: limit is 70% of the peak
assert ok(why(ctx(equity=7000, cash=7000, day_start=7000)))
assert has(why(ctx(equity=6999, cash=6999, day_start=6999)), "drawdown")
# 5. daily loss: at or below 85% of the day start, or already stopped
assert ok(why(ctx(equity=8501, cash=8501)))
assert has(why(ctx(equity=8500, cash=8500)), "daily loss")
assert ok(why(ctx(equity=9000, cash=9000)))           # recovered the same day: picks resume, as in run_once
assert ok(why(ctx(day_start=0)))                     # no day start yet: no false stop
# 6. at risk: 70% of equity minus exposure, resting and this scan's orders
c = ctx(exposure=6000, resting_cost=900)             # room 7000 - 6900 = 100
assert ok(why(c, cost=100)) and has(why(c, cost=101), "at risk")
c.commit(50)
assert has(why(c, cost=100), "at risk") and ok(why(c, cost=50))
# 7. cash: cash minus resting minus 3% reserve minus this scan's orders
c = ctx(cash=1000, resting_cost=500)                 # room 1000 - 500 - 300 = 200
assert ok(why(c, cost=200)) and has(why(c, cost=201), "cash")
c.release(100)                                       # make_room freed a resting order
assert ok(why(c, cost=300)) and has(why(c, cost=301), "cash")
# 8. new orders per scan
c = ctx()
for _ in range(10):
    assert ok(why(c, cost=10)); c.commit(10)
assert has(why(c, cost=10), "new orders")
# 9. per order ceiling: 13.5% of equity
assert ok(why(ctx(), cost=1350)) and has(why(ctx(), cost=1351), "ceiling")

# reduce-only and position reducing orders pass every limit except DRY_RUN, even with no context
for kw in ({"paused": True}, {"location_blocked": True}):
    assert ok(why(None, reducing=True, **kw))
assert ok(why(ctx(equity=1, cash=1), cost=10**6, reducing=True))

# fail closed: no context, a stale context, an unreadable order
assert has(why(None), "no scan context")
assert ok(why(ctx(created=NOW - risk.CTX_MAX_AGE_S)))
assert has(why(ctx(created=NOW - risk.CTX_MAX_AGE_S - 1)), "old")
assert has(why(ctx(), cost=None), "unreadable")
assert risk.try_cost_c({"ticker": "X"}, 0) is None and risk.try_cost_c({"count": "x", "price": "0.1"}, 0) is None

# shared cost formula: NO price from a YES priced "ask", YES price on a "bid", fee rounded up per order
ask = {"side": "ask", "count": "6.00", "price": "0.0300"}           # buy 6 NO at 97c
assert risk.order_price_c(ask) == 97 and risk.order_count(ask) == 6
assert risk.order_cost_c(ask, 0.0) == 582
assert risk.order_cost_c(ask, 0.0175) == 582 + 1                    # ceil(0.0175*6*0.97*0.03*100) = 1
assert risk.order_cost_c(ask, 0.07) == 582 + risk.fee_cents(6, 97, 0.07)
bid = {"side": "bid", "count": "3.00", "price": "0.5500"}           # buy 3 YES at 55c
assert risk.order_cost_c(bid, 0.0) == 165
for p in range(1, 100):                                             # every price survives the YES round trip
    body = {"side": "ask", "count": "2.00", "price": f"{(100 - p) / 100:.4f}"}
    assert risk.order_price_c(body) == p, p
assert risk.ENFORCE is True, "blocking since Joan's approval on Dec 9 2026; changing it needs his approval and a restart"
print("All risk gate checks passed.")
