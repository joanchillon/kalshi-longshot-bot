"""K7: the one risk gate every new order passes, inside engine.submit_order().

Same limits the scan already applies in run_once (no new numbers): pause flag, drawdown pause,
daily loss stop, at risk cap, cash and reserve, new orders per scan, a per order ceiling, the
loss cap per date (K2b),
DRY_RUN and the location block. Orders that can only shrink a position (reduce_only, or a fill
that moves the position toward zero) are exempt, as they are from the pause today.

K-MICRO (micro.py): orders of kind "micro" also pass micro_reasons(), which always blocks, even with ENFORCE off.

ENFORCE = True (Joan, Dec 9 2026, after 74 real orders from Dec 6 23:34Z with no would_risk_block and
no risk_gate_error): an order that breaks a limit is refused (risk_block row, RiskBlocked raised) and a
bug in the gate blocks too (fails closed). Setting it back to False (log only) is a live change: Joan's
approval and a restart.

Pure module: no network, no files, no exchange client. engine.py passes in everything it needs.
"""
import math
import time

import micro

ENFORCE = True
CTX_MAX_AGE_S = 5 * 60        # a scan context older than this is stale: new orders blocked


class RiskBlocked(RuntimeError):
    """The risk gate refused a new order. A RuntimeError, so every caller that logs order errors
    already handles it."""


def fee_cents(count, price_c, rate):
    """Kalshi fee for one order, rounded up to the cent per order (same formula as engine.fee_cents)."""
    if not rate or rate <= 0:
        return 0
    p = price_c / 100
    return math.ceil(rate * count * p * (1 - p) * 100 - 1e-9)


def order_price_c(body):
    """Cents we pay per contract. V2 orders are priced in YES terms: side "ask" sells YES, i.e.
    buys NO at 100 - YES; side "bid" buys YES at the YES price."""
    yes_c = int(round(float(body["price"]) * 100))
    return 100 - yes_c if str(body.get("side")) == "ask" else yes_c


def order_count(body):
    return int(round(float(body["count"])))


def order_cost_c(body, fee_rate):
    """What one order can cost if it fully fills: contracts x price paid + fee. The one cost
    formula for run_once, add_on_spikes and this gate."""
    n, p = order_count(body), order_price_c(body)
    return n * p + fee_cents(n, p, fee_rate)


def try_cost_c(body, fee_rate):
    """order_cost_c, or None when the body has no readable count or price."""
    try:
        return order_cost_c(body, fee_rate)
    except (KeyError, TypeError, ValueError):
        return None


class ScanContext:
    """What the gate knows about the account during one scan. Built by run_once right after
    manage_existing (so orders it cancelled are not counted), updated as orders go out."""

    def __init__(self, *, cash, equity, exposure, resting_cost, dd_peak, day_start,
                 positions, limits, created=None, date_risk=None):
        self.cash, self.equity = cash, equity
        self.exposure, self.resting_cost = exposure, resting_cost
        self.dd_peak, self.day_start = dd_peak, day_start
        self.positions = positions
        self.limits = limits          # dict: drawdown_pause, daily_loss, max_at_risk, cash_reserve,
        #                               max_new_orders, max_order_frac
        self.date_risk = dict(date_risk or {})   # K2b: cents at risk per date (positions + resting)
        self.committed = 0            # cents sent (or maybe sent) this scan
        self.new_orders = 0
        # K-MICRO: used cents (micro.py) from the ledger (max with Kalshi's record) when the scan started, or None
        # when the ledger can't be trusted (micro_error says why); micro_committed adds micro orders of this scan
        self.micro_base, self.micro_error, self.micro_committed = None, "micro ledger not loaded", 0
        self.micro_idea_base, self.micro_idea_committed = {}, {}   # the same per idea (15 USD cap each)
        self.created = time.time() if created is None else created

    def commit(self, cost_c, kind="entry", date=None, idea=None):
        """An order went out, or may have (uncertain answer): count its cost, and for a new pick
        ("entry") the order too. Add-ons don't count toward the per scan order limit, as in run_once.
        date: the order's date (K2b), so later orders that day see it."""
        self.committed += cost_c
        if date is not None:
            self.date_risk[date] = self.date_risk.get(date, 0) + cost_c
        if kind in ("entry", "micro"):
            self.new_orders += 1
        if kind == "micro":
            self.micro_committed += cost_c
            self.micro_idea_committed[idea] = self.micro_idea_committed.get(idea, 0) + cost_c

    def release(self, cost_c, date=None):
        """make_room cancelled one of our resting orders: that money is free again (and off its date)."""
        self.resting_cost -= cost_c
        if date is not None:
            self.date_risk[date] = self.date_risk.get(date, 0) - cost_c


def reasons(body, ctx, *, cost_c, now, dry_run, paused, location_blocked, reducing, kind="entry", date=None,
            micro_info=None):
    """Every limit this order breaks, in plain words. Empty list means it may go out.
    cost_c None means the order's size or price could not be read: blocked (fail closed)."""
    if dry_run:
        return ["DRY_RUN is on: no order goes out"]
    if reducing:
        return []                                    # closing or shrinking is always allowed
    out = []
    if cost_c is None:
        return ["order size or price unreadable"]
    if paused:
        out.append("PAUSED.flag is set")
    if location_blocked:
        out.append("LOCATION_BLOCKED.flag is set")
    if ctx is None:
        return out + ["no scan context: new orders only from inside a scan"]
    if now - ctx.created > CTX_MAX_AGE_S:
        return out + [f"scan context is {int(now - ctx.created)} s old"]
    L = ctx.limits
    if ctx.equity < (1 - L["drawdown_pause"]) * ctx.dd_peak:
        out.append(f"equity {ctx.equity} below the drawdown limit of peak {ctx.dd_peak}")
    # recomputed from equity like run_once does each scan: if equity recovers the same day, picks
    # resume (closing the day for good would be a limit change of its own, like R5)
    if ctx.day_start and ctx.equity <= ctx.day_start * (1 - L["daily_loss"]):
        out.append("daily loss stop")
    risk_room = int(L["max_at_risk"] * ctx.equity) - ctx.exposure - ctx.resting_cost - ctx.committed
    if cost_c > risk_room:
        out.append(f"at risk cap: order {cost_c}c, room {risk_room}c")
    cash_room = ctx.cash - ctx.resting_cost - int(L["cash_reserve"] * ctx.equity) - ctx.committed
    if cost_c > cash_room:
        out.append(f"cash: order {cost_c}c, room {cash_room}c")
    if kind in ("entry", "micro") and ctx.new_orders >= L["max_new_orders"]:
        out.append(f"{ctx.new_orders} new orders already this scan (max {L['max_new_orders']})")
    ceiling = int(L["max_order_frac"] * ctx.equity)
    if cost_c > ceiling:
        out.append(f"order {cost_c}c above the per order ceiling {ceiling}c")
    date_cap = L.get("max_per_settle_date")
    if date is not None and date_cap and cost_c > 0:
        at_risk = ctx.date_risk.get(date, 0)
        if at_risk + cost_c > int(date_cap * ctx.equity):
            out.append(f"date {date}: {at_risk}c at risk + order {cost_c}c above {int(date_cap * ctx.equity)}c")
    if kind == "micro":
        out += micro_reasons(body, ctx, cost_c, micro_info or {})
    return out


def micro_reasons(body, ctx, cost_c, info):
    """K-MICRO rules on top of the general ones (see micro.py). cost_c is the taker cost. info: idea, category
    (the series category, "" if unknown), paused (MICRO_PAUSED.flag). These always block, whatever ENFORCE says."""
    out = []
    ticker = str(body.get("ticker") or "")
    idea_id = info.get("idea") or ""
    idea = micro.IDEAS.get(idea_id)
    if not micro.MICRO_ENABLED:
        out.append("micro: MICRO_ENABLED is off")
    if info.get("paused"):
        out.append("micro: MICRO_PAUSED.flag is set")
    if not idea or not idea.get("enabled"):
        out.append(f"micro: idea {idea_id!r} not enabled")
    elif ticker.split("-")[0] not in idea.get("series", ()):
        out.append(f"micro: series of {ticker} not in idea {idea_id}")
    if not str(body.get("client_order_id") or "").startswith(f"{micro.COID_PREFIX}{idea_id}-"):
        out.append("micro: client_order_id must start with mic-<idea>-")
    cat = str(info.get("category") or "").strip()
    if not cat:
        out.append("micro: series category unknown")
    if micro.is_sports(ticker, cat):
        out.append("micro: sports never")
    if cost_c > micro.PER_BET_CAP_C:
        out.append(f"micro: bet {cost_c}c above {micro.PER_BET_CAP_C}c (taker fee)")
    if ctx.micro_base is None:
        out.append(f"micro: {ctx.micro_error}")
    elif ctx.micro_base + ctx.micro_committed + cost_c > micro.TOTAL_CAP_C:
        out.append(f"micro: {ctx.micro_base + ctx.micro_committed}c used + {cost_c}c above {micro.TOTAL_CAP_C}c")
    if ctx.micro_base is not None:
        used = ctx.micro_idea_base.get(idea_id, 0) + ctx.micro_idea_committed.get(idea_id, 0)
        if used + cost_c > micro.IDEA_CAP_C:
            out.append(f"micro: idea {idea_id} {used}c used + {cost_c}c above {micro.IDEA_CAP_C}c")
    return out
