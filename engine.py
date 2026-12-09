"""
Kapp NO engine
==============
Buys NO with resting maker orders and holds to settlement. What it trades and at what
prices lives in rules.py (weather tails 2 to 4.5c, weather middles 30 to 80c, the cheap NO
band 50 to 90c on non-weather types); sizing and forecast checks in edges.py.

Runs on the Render server (server.py) and is synced by GitHub Actions (remote_run.py).
The key comes from the server's settings; config.json (copied from config.example.json,
never committed) only matters when running it by hand.

Safety built in:
  * 3% of equity per pick (9% on weather middles the forecast says are overpriced).
  * One position per event, at most 4 per series and 5 per weather city.
  * Pauses itself if equity falls 30% from its peak (delete PAUSED.flag to resume);
    stops new picks for the day after a 15% daily loss.
  * Unfilled orders expire after 30 minutes and are repriced on the next scan.
"""

import argparse
import base64
import csv
import datetime as dt
import json
import math
import re
import os
import sys
import time
import endpoints
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")   # Kapp's day (follows daylight saving)
import uuid

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

import edges
import micro
import risk
import rules

# ---------------------------------------------------------------- settings
API_KEY_ID = "PASTE_YOUR_KEY_ID_HERE"
PRIVATE_KEY_FILE = "kapp_private_key.pem"
DRY_RUN = True                     # flip to False when you are happy

BASE = endpoints.API
API = "/trade-api/v2"

# What counts as a lowprob (YES price, cents)
# widest range of any market type (rules.py narrows it per type); was a fixed 5c floor,
# which silently blocked the 2-5c weather picks the backtest liked best
YES_MIN = min(r["yes"][0] for r in rules.TYPES.values() if r)
YES_MAX = max([r["yes"][1] for r in rules.TYPES.values() if r] + [90])   # 90: non-weather cheap NO band
MAX_SPREAD = 3                     # skip markets with a wider bid/ask gap (cents)
MIN_VOLUME_24H = 300               # contracts traded in the last day
# widest window of any market type (rules.py narrows it). These were fixed at 1 hour and
# 8 days, which quietly cut gas's last half hour and politics' 7 to 14 day window
MIN_HOURS_TO_CLOSE = min(r["cutoff_h"] for r in rules.TYPES.values() if r)
MAX_DAYS_TO_CLOSE = max(r["max_days"] for r in rules.TYPES.values() if r)
MIN_NET_RETURN = 0.02              # at least 2% profit per win after fees

# Money management
CASH_RESERVE = 0.03                # small buffer for fees and rounding
MAX_NEW_ORDERS_PER_RUN = 10
MAX_PER_SERIES = 4                 # 4 vs 2 (year, real fills): same money on the unseen half, +7% on the year, worst drop 29% -> 15%
MAX_PER_CITY = 5          # sweep: a cap of 2 cost money over the year; 5 is about the same as none
MAX_PER_WEATHER_SYSTEM = 99  # was 3; full year real fills: no cap $641 vs $538 (cap 3), same worst drop
MAX_PER_CATEGORY = 25              # many small picks beat few big ones (year simulation)
MAX_PER_WEATHER = 50               # weather tails and middle brackets were each simulated with 25
DRAWDOWN_PAUSE = 0.30              # pause if equity falls 30% from peak
DAILY_LOSS_LIMIT = 0.15            # no new picks for the rest of the day after losing 15% today
MAX_AT_RISK = 0.70                 # open picks plus resting orders: at most 70% of equity
                                   # (Joan, Dec 5 2026: 95% -> 70% until the new backtests are in)
MAX_PER_SETTLE_DATE = 0.075        # K2b (Joan, Dec 7 2026, "K2b 7,5%"): open picks plus resting orders on
                                   # markets of one date (the date in the ticker) can lose at most 7.5% of
                                   # equity; checked order by order, an order that would go past it is skipped
# Drawdown peak restarted here (Joan, Dec 5 2026, when resuming on weather tails only): the 30%
# pause is measured from the highest equity since this time. The all time peak_equity_c is kept
# as is for the record and health checks. Set to "" to measure from the all time peak again.
DD_PEAK_SINCE = "2026-12-05T19:45:00+00:00"
# A1 (plan parada_sin_github, Joan Dec 9 2026): set by server.py when no sync has reached the engine for
# SYNC_STALE_MIN minutes. The scan then acts as paused (entries cancelled, no new ones, no amends) without
# writing PAUSED.flag; it lifts by itself at the next sync, which also brings any stop sent through the repo.
SYNC_STALE = False
STALE_ORDER_HOURS = 30 / 60        # keep our place in line; the 1-minute guard pulls orders when YES climbs
ORDER_LIFETIME_MIN = 30            # unfilled orders expire on Kapp after this (matches STALE_ORDER_HOURS)
# Renew by amend (plan kalshi amend_cola, Joan Dec 8 2026): for AMEND_RENEW_PCT% of tickers (stable
# hash, the "amend" arm of K-ADV) a resting entry about to expire gets only its expiry pushed on, which
# keeps its place in the queue; the other tickers ("control") expire and are posted again as before.
# Off (0) unless the environment sets it; 0 behaves exactly as before.
def _pct(v):
    try:
        return max(0, min(100, int(str(v).strip() or 0)))
    except ValueError:
        return 0
AMEND_RENEW_PCT = _pct(os.environ.get("AMEND_RENEW_PCT", "0"))
AMEND_RENEW_LEFT_MIN = 8           # renew when this little life is left (scans run every 3 min)
AMEND_MAX_PER_RUN = 20             # amends per scan; past this the order just expires
AMEND_MAX_ERRORS_DAY = 3           # this many failed amends in a UTC day: no more amends until the next UTC day
# Stop-loss OFF: over 16,354 backtested picks, holding to the end made +1.49% per $1;
# selling at YES 50c made +1.05%, at 30c +0.71%, at 15c -0.16%. Set a number to turn it back on.
STOP_LOSS_YES_C = None
MAX_RECENT_MOVE = 0.5              # skip if YES rose 50%+ since yesterday (news)
RECENT_MOVE_MIN_C = 3              # ...and by at least 3c (1c to 2c is noise on cheap markets)
MAKER_FEE_RATE = 0.0175            # assumed until the series' real fee type is known
LOOP_MINUTES = 30

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, endpoints.env("ENGINE_DATA_DIR", "DATA_DIR", ""))
os.makedirs(DATA_DIR, exist_ok=True)
LOG_FILE = os.path.join(DATA_DIR, "engine_log.csv")
EQUITY_FILE = os.path.join(DATA_DIR, "equity.csv")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
# Caches the engine rebuilds by itself (K18): kept next to the state on the server, never
# synced to GitHub, so state.json stays small and is written fast.
CACHE_FILE = os.path.join(DATA_DIR, "cache.json")
CACHE_KEYS = ("scanlog", "wx_normals", "book_flags", "certain_ctrl_seen", "certain_v2_yb")   # last three: research logs (dedup only)
PAUSE_FLAG = os.path.join(DATA_DIR, "PAUSED.flag")
# Kalshi refused a new order because of where we are (HTTP 403 on order create). Its docs say not
# to retry these, so the engine stops opening positions until a person checks the account and
# deletes this file. Monitoring, settlements, cancels and reduce only orders keep working.
LOCATION_FLAG = os.path.join(DATA_DIR, "LOCATION_BLOCKED.flag")
# K-MICRO ledger and stop flag: in ENGINE_DATA_DIR (persistent, outside the git tree the sync pulls)
MICRO_LEDGER = os.path.join(DATA_DIR, micro.LEDGER_NAME)
MICRO_PAUSE_FLAG = os.path.join(DATA_DIR, micro.PAUSE_NAME)
# optional: a folder where a location block also drops an alert file at once (the Oracle outbox),
# instead of waiting for the next 30 minute sync. Unset: the sync sends the alert.
ALERT_OUTBOX = os.environ.get("KAPP_ALERT_OUTBOX", "")
FORBIDDEN_SKIP_H = 24            # a market whose order got a non location 403 is skipped this long
FORBIDDEN_ESCALATE = 3           # this many different markets with such 403s in a day: block like a location refusal
SETTLE_FILE = os.path.join(DATA_DIR, "settlements.csv")
FILL_FILE = os.path.join(DATA_DIR, "fill_quality.csv")
FEATURE_FILE = os.path.join(DATA_DIR, "pick_features.csv")
CERTAIN_FILE = os.path.join(DATA_DIR, "certain_no.csv")
# data accuracy logs (no picks): what the market looked like when we decided, what really
# happened to every order we posted, and the raw station readings weather picks settle on
SCANLOG_FILE = os.path.join(DATA_DIR, "scan_log.csv")
SCANLOG_FIELDS = ["time", "ticker", "yes_bid_c", "yes_ask_c", "volume_24h", "hours_left", "decision",
                  "yes_depth3", "no_depth3"]
ORDERS_FILE = os.path.join(DATA_DIR, "order_outcomes.csv")
ORDERS_FIELDS = ["order_id", "ticker", "placed", "ended", "no_price_c", "count", "filled", "status",
                 "touch_trades", "through_trades", "touch_contracts", "first_touch_min"]
# Amend arm of K-ADV: one row per finished order while renewing is on, joined to order_outcomes by
# order_id (a file of its own: order_outcomes.csv is raw data and its header is never rewritten)
ARMS_FILE = os.path.join(DATA_DIR, "order_arms.csv")
ARMS_FIELDS = ["order_id", "ticker", "placed", "ended", "arm", "renewals"]
METAR_FILE = os.path.join(DATA_DIR, "metar.csv")
METAR_FIELDS = ["station", "obs_time", "temp_c"]
SCANLOG_TYPES = ("politics", "elections", "financial")   # live log of "result already known" markets
CERTAIN_FIELDS = ["time", "ticker", "yes_bid_c", "yes_ask_c", "no_ask_c", "volume_24h", "high_so_far_f",
                  "yes_min_f", "hours_to_close"]
# Research logs, LOG ONLY (SK-1, SK-2, SK-3, K-C3; Dec 9 2026). They never change what is ordered,
# priced, sized, cancelled or paused, make no extra API calls (they read the market row, the order
# book the scan already asked for and the METAR readings the engine already fetched), and a failure
# in them is one "warn" row and nothing else. Files with new columns are NEW files: certain_no.csv
# and picks.csv are raw data and keep their header and their rows exactly as before.
# SK-1/SK-2: certain_no_v2.csv = certain_no.csv's columns, then (at the end) yes_bid_size, tipo,
#   low_so_far_f, lluvia_in, mercado_tipo. tipo "primera": the same row certain_no.csv gets (one per
#   ticker and day); "cambio_bid": later that day the YES bid goes 0 -> >0 on a ticker already logged;
#   "control": a same-day weather market the reading has NOT decided, NO ask (100 - YES bid) 90 to 97c,
#   once a day per market. mercado_tipo: max (KXHIGH), min (KXLOW), mas_de_x (strike_type greater),
#   lluvia (KXRAIN); empty otherwise. lluvia_in stays empty for now (no observed rain in the engine).
#   certain_no.csv keeps being written exactly as before; a reader reads both (same first columns).
CERTAIN_V2_ON = True
CERTAIN_V2_FILE = os.path.join(DATA_DIR, "certain_no_v2.csv")
CERTAIN_V2_FIELDS = CERTAIN_FIELDS + ["yes_bid_size", "tipo", "low_so_far_f", "lluvia_in", "mercado_tipo"]
CERTAIN_CTRL_NO = (90, 97)        # control rows: NO cost in cents, both ends included
# SK-3: picks_v2.csv = picks.csv's columns + the newest METAR reading of the city's station at or
# before the fill (from the readings the engine already holds) and its age in minutes at the fill.
PICKS_V2_ON = True
PICKS_V2_FILE = os.path.join(DATA_DIR, "picks_v2.csv")
# K-C3: one row per weather candidate whose book the scan read, at most one every 30 min per ticker
# and flag value (so a book that turns marked is logged at once). marcado = edges.yes_pressure's rule
# read from "orderbook_fp" (the live filter reads only the old "orderbook" key and never fires: data
# audit A3); yes_cerca / no_cerca = contracts within 3c of each side's best bid. arm ("salta" or
# "coloca") is ONLY a label by a salted stable hash: the engine skips nothing. order_id = the order
# placed on that ticker in that scan, or "skip". Rows wait in memory until the scan's orders are sent.
BOOK_FLAGS_ON = True
BOOK_FLAGS_FILE = os.path.join(DATA_DIR, "book_flags.csv")
BOOK_FLAGS_FIELDS = ["time", "ticker", "no_price_c", "arm", "marcado", "yes_cerca", "no_cerca", "order_id"]
BOOK_FLAGS_EVERY_S = 1800
# Shadow test, LOG ONLY (Joan, Dec 6 2026): late near-certain favorites. Markets with YES 94 to 98c,
# 1 to 6 hours before the end, not sports, spread 2c or less. Logged once per market with the price we
# would have paid; never ordered, never a candidate, no extra API calls. Runs for SHADOW_LF_DAYS from
# its first row, then stops by itself. Research: data/research/late_favorites.md.
SHADOW_LF_FILE = os.path.join(DATA_DIR, "shadow_late_favorites.csv")
SHADOW_LF_FIELDS = ["time", "ticker", "series", "category", "yes_bid_c", "yes_ask_c", "yes_mid",
                    "hours_left", "volume_24h", "would_pay_c", "ends",
                    # liquidity, from the same market row (no extra calls): contracts offered at the YES
                    # ask (what we could have bought at would_pay_c), the bid side, that ask in dollars,
                    # all time volume and open interest
                    "yes_ask_size", "yes_bid_size", "ask_depth_usd", "volume_total", "open_interest"]
SHADOW_LF_ON = True
SHADOW_LF_DAYS = 14
SHADOW_LF_YES = (94, 98)          # YES mid, cents: 94 <= mid < 98
SHADOW_LF_HOURS = (1, 6)          # hours before the end
SHADOW_LF_MAX_SPREAD = 2
SHADOW_LF_MIN_VOLUME = 100        # contracts traded in the last day (research: 100+ before the snapshot)
SHADOW_LF_SPORT_WORDS = ("GAME", "MATCH", "SPREAD", "BTTS", "FIGHT", "ADVANCE")   # series not yet categorized
PICK_FILE = os.path.join(DATA_DIR, "picks.csv")          # every fill the engine gets, for the Picks sheet
PICK_FIELDS = ["fill_time", "ticker", "contracts", "no_price_c", "cost_usd"]
PICKS_V2_FIELDS = PICK_FIELDS + ["metar_station", "metar_obs_time", "metar_age_min"]
# Tax records (K-fiscal, CONTEXTO 8): EVERY fill Kalshi reports, buys and sells, any side, with its ids
# and fee, so each row can be matched with Kalshi's own P&L report. picks.csv stays as it is.
ALL_FILL_FILE = os.path.join(DATA_DIR, "fills.csv")
ALL_FILL_FIELDS = ["created_time", "trade_id", "order_id", "ticker", "side", "action", "count",
                   "yes_price_c", "no_price_c", "fee_c", "is_taker"]
FEATURE_FIELDS = ["time", "ticker", "mtype", "yes_mid", "spread", "hours_left", "vol24",
                  "yes_move_24h", "yes_move_open", "book_yes_top3", "book_no_top3", "book_ratio",
                  "yes_taker_1h", "no_taker_1h", "yes_trades_1h", "biggest_yes_1h", "temp_margin_f",
                  "score"]
# every order with the engine's own estimate, scored against results later (scorecard.py)
PRED_FILE = os.path.join(DATA_DIR, "predictions.csv")
PRED_FIELDS = ["time", "ticker", "mtype", "kind", "yes_mid", "no_price_c", "frac", "model_yes_pct", "gap"]
# execution research: the full order book when we post, and our place in the queue while we wait
BOOK_FILE = os.path.join(DATA_DIR, "order_books.csv")
BOOK_FIELDS = ["time", "ticker", "no_price_c", "count", "book"]
QUEUE_FILE = os.path.join(DATA_DIR, "queue_positions.csv")
QUEUE_FIELDS = ["time", "order_id", "ticker", "queue_position"]
CLV_FILE = os.path.join(DATA_DIR, "clv.csv")
CONFIG_FILE = os.path.join(HERE, "config.json")


def load_config():
    """Override the defaults above with values from config.json, if present."""
    if not os.path.exists(CONFIG_FILE):
        return
    with open(CONFIG_FILE) as f:
        cfg = json.load(f)
    g = globals()
    for key, val in cfg.items():
        name = key.upper()
        if name in g and not name.startswith("_"):
            g[name] = val
        else:
            print(f"config.json: unknown setting {key!r} ignored")


def load_env():
    """GitHub Actions passes secrets as environment variables."""
    global API_KEY_ID, DRY_RUN
    if endpoints.env("K_API_KEY_ID", "API_KEY_ID"):
        API_KEY_ID = endpoints.env("K_API_KEY_ID", "API_KEY_ID").strip()
    if os.environ.get("DRY_RUN"):
        DRY_RUN = os.environ["DRY_RUN"].strip().lower() not in ("false", "0", "no")


# ---------------------------------------------------------------- API client
# ---------------------------------------------------------------- production lease
# Every order this engine creates goes through submit_order(), and only the machine named in
# data/lease.json may send it. Always on: there is no switch to turn it off. Anything unclear
# blocks orders (cancels still work): unreadable lease, other owner, missing or invalid host name.
# A live engine refuses to start without a valid ENGINE_HOST_ID (check_live_config).
HOST_ID = os.environ.get("ENGINE_HOST_ID", "").strip()
HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
# public raw URL: works only while the repo is public; a private repo makes this fail (orders blocked)
# until LEASE_FILE (Oracle's synced copy) or an authenticated read is used instead
LEASE_URL = os.environ.get("LEASE_URL") or f"https://raw.githubusercontent.com/{endpoints.REPO}/main/data/lease.json"
LEASE_FILE = os.environ.get("LEASE_FILE", "")
LEASE_CACHE_S = 60
_lease = {"t": 0.0, "ok": False}


def host_valid(h=None):
    h = HOST_ID if h is None else h
    return bool(HOST_RE.match(h or "")) and h != "none"


def lease_ok(force=False):
    if not host_valid():
        return False
    if not force and time.time() - _lease["t"] < LEASE_CACHE_S:
        return _lease["ok"]
    ok = False
    try:
        if LEASE_FILE:
            with open(LEASE_FILE) as f:
                lease = json.load(f)
        else:
            r = requests.get(LEASE_URL, params={"t": int(time.time())}, timeout=10,
                             headers={"Cache-Control": "no-cache"})
            r.raise_for_status()
            lease = r.json()
        ok = lease.get("owner") == HOST_ID
    except Exception:
        ok = False
    _lease.update(t=time.time(), ok=ok)
    return ok


def check_live_config():
    """A live engine (DRY_RUN off) must have a valid host name; otherwise refuse to start."""
    if not DRY_RUN and not host_valid():
        msg = f"refusing to start live: ENGINE_HOST_ID {HOST_ID!r} missing or invalid (DRY_RUN is false)"
        print(msg, file=sys.stderr)
        raise SystemExit(2)


def submit_order(k, body, fee_rate=None, kind="entry", path="/portfolio/events/orders", idea=None):
    """The only way this engine creates an order (new picks, add-ons, stop losses) or amends one
    (kind "amend": expiry only, path /portfolio/events/orders/{id}/amend). Two checks, always in
    this order: the production lease, then the risk gate (K7, risk.py). kind: "entry" (new pick),
    "add_on", "stop_loss", "amend" or "micro" (K-MICRO test budget, with its idea id); entries and
    micro orders count toward MAX_NEW_ORDERS_PER_RUN. A micro order gets its ledger "intent" line
    before it is sent; if that line can't be written, it is not sent."""
    if not lease_ok():
        raise RuntimeError(f"production lease not held by {HOST_ID or '?'}: order not sent")
    try:
        cost, reducing = risk_gate(body, fee_rate, kind, idea=idea)
    except risk.RiskBlocked:
        raise
    except Exception as e:                 # a bug in the gate: blocking mode fails closed,
        log(["risk_gate_error", body.get("ticker", ""), "", "", "", "", f"{type(e).__name__}: {str(e)[:150]}"])
        if risk.ENFORCE or kind == "micro":   # as a RiskBlocked (a RuntimeError), so callers handle it like
            raise risk.RiskBlocked(f"risk gate error: {type(e).__name__}") from e   # any refused order
        cost, reducing = None, False       # log only mode lets the order go and says so
    coid = body.get("client_order_id", "")
    if kind == "micro":
        delta = order_delta(body) or 0
        try:
            micro.append(MICRO_LEDGER, {"ev": "reduce" if reducing else "intent", "coid": coid, "idea": idea,
                                        "ticker": body.get("ticker", ""), "cost_c": cost or 0,
                                        "price_c": risk.order_price_c(body),
                                        **({"delta": delta} if reducing else {"dir": (delta > 0) - (delta < 0)})})
        except Exception as e:
            log(["micro_block", body.get("ticker", ""), "", "", "", "", f"ledger write failed: {type(e).__name__}"])
            raise risk.RiskBlocked(f"micro ledger write failed: {type(e).__name__}") from e
    ctx = _scan_ctx
    try:
        resp = k.req("POST", path, body=body)
    except OrderUncertain:
        if ctx is not None and not reducing:
            ctx.commit(cost or 0, kind, ticker_date(body.get("ticker")), idea=idea)   # it may exist: count it
        _micro_note(kind, reducing, coid, "uncertain")
        raise
    except (ComplianceBlock, OrderForbidden, OrderRejected):
        _micro_note(kind, reducing, coid, "rejected")   # a definite 4xx or a local location block: never created
        raise
    if ctx is not None and not reducing:
        ctx.commit(cost or 0, kind, ticker_date(body.get("ticker")), idea=idea)
    _micro_note(kind, reducing, coid, "sent", order_id=((resp or {}).get("order") or resp or {}).get("order_id", ""))
    if kind == "micro":
        log(["micro_order", body.get("ticker", ""), risk.order_price_c(body), body.get("count", ""),
             f"{(cost or 0) / 100:.2f}", "", f"idea {idea} | {coid}" + (" | reduce" if reducing else "")])
    return resp


def _micro_note(kind, reducing, coid, ev, **extra):
    """Closing ledger line of a micro order. If it can't be written the intent stays open and keeps counting
    in full (fail closed), so a failure here is only logged."""
    if kind != "micro" or reducing:
        return
    try:
        micro.append(MICRO_LEDGER, dict({"ev": ev, "coid": coid}, **extra))
    except Exception as e:
        log(["warn", "", "", "", "", "", f"micro ledger {ev} line for {coid}: {type(e).__name__}"])


# ---------------------------------------------------------------- risk gate (K7)
# One place every new order is checked against the account limits, whatever code path sends it.
# Same numbers run_once already applies; reduce-only orders are exempt. While risk.ENFORCE is
# False it only logs "would_risk_block" rows; see risk.py.
_scan_ctx = None          # risk.ScanContext of the scan in progress (set by run_once)


def risk_limits():
    """The gate's limits, read from the live settings each time (no copies of the numbers)."""
    return {"drawdown_pause": DRAWDOWN_PAUSE, "daily_loss": DAILY_LOSS_LIMIT,
            "max_at_risk": MAX_AT_RISK, "cash_reserve": CASH_RESERVE,
            "max_new_orders": MAX_NEW_ORDERS_PER_RUN, "max_per_settle_date": MAX_PER_SETTLE_DATE,
            # run_once allows max(1.5 x pick budget, 3%); the biggest pick budget is
            # max(SIZE_MAX, MID_BOOST_FRAC), so this ceiling never blocks what run_once allows
            "max_order_frac": max(1.5 * max(edges.SIZE_MAX, edges.MID_BOOST_FRAC), 0.03)}


def order_cost_c(body, fee_rate=None):
    """Full fill cost of an order in cents (risk.order_cost_c; default fee is the maker rate)."""
    return risk.order_cost_c(body, MAKER_FEE_RATE if fee_rate is None else fee_rate)


def risk_gate(body, fee_rate=None, kind="entry", idea=None):
    """Check one order against the limits. Returns (cost in cents, reduces a position). Raises
    risk.RiskBlocked only when risk.ENFORCE is on; otherwise logs what it would have blocked."""
    # an amend keeps the same order, price and size: nothing new at risk (its money is already in
    # the resting orders), but pause, location, drawdown and day stop still apply
    if kind == "micro":
        fee_rate = TAKER_FEE_RATE           # K-MICRO: every limit counted with the taker fee (worst case)
    cost = 0 if kind == "amend" else risk.try_cost_c(body, MAKER_FEE_RATE if fee_rate is None else fee_rate)
    ctx = _scan_ctx
    try:
        reducing = reduces_position(body, ctx.positions if ctx is not None else [])
        if reducing and kind == "micro":  # only a micro position may be closed outside the micro rules
            reducing = _micro_reduces(body)
    except Exception:
        reducing = False                  # can't tell: treat it as a new order
    why = risk.reasons(body, ctx, cost_c=cost, now=time.time(), dry_run=DRY_RUN,
                       paused=os.path.exists(PAUSE_FLAG) or SYNC_STALE, location_blocked=location_blocked(),
                       reducing=reducing, kind=kind, date=ticker_date(body.get("ticker")),
                       micro_info=_micro_info(body, idea) if kind == "micro" else None)
    if why:
        note = "; ".join(why)[:200]
        row = [body.get("ticker", ""), body.get("price", ""), body.get("count", ""),
               "" if cost is None else f"{cost / 100:.2f}", ""]
        if risk.ENFORCE or kind == "micro":   # micro orders are always blocked by any rule (K-MICRO)
            log(["micro_block" if kind == "micro" else "risk_block"] + row + [note])
            raise risk.RiskBlocked("risk gate: " + note)
        log(["would_risk_block"] + row + [note])
    return cost, reducing


_micro_category = None    # series -> category, set by run_once (cached series lookups); None outside a scan


def micro_category_fn(k, st):
    """series -> category through edges.series_category and its weekly cache in st["series_cat"], which the main
    strategy shares (maker fee and category checks): the fetch must return the series object, unwrapped from
    Kalshi's {"series": {...}} answer, exactly like edges.check's fetch."""
    return lambda ser: edges.series_category(ser, st, lambda x: k.req("GET", f"/series/{x}").get("series", {}))


def _micro_reduces(body):
    """True only if this order just shrinks what earlier micro orders filled on its ticker (per the ledger),
    without crossing zero. Unreadable ledger or direction: False (the order gets every micro rule)."""
    d = order_delta(body)
    if not d:
        return False
    h = micro.held(micro.read_ledger(MICRO_LEDGER)).get(body.get("ticker", ""), 0)
    return h != 0 and (h > 0) != (d > 0) and abs(d) <= abs(h)


def _micro_info(body, idea):
    ser = series_of(str(body.get("ticker") or ""))
    try:
        cat = _micro_category(ser) if _micro_category else ""
    except Exception:
        cat = ""                          # unknown category: the micro rules block it
    return {"idea": idea, "category": cat, "paused": os.path.exists(MICRO_PAUSE_FLAG)}


_micro_kalshi_floor = None   # "used" by Kalshi's own record of mic- orders ({"total", "ideas", "t"}), or None
MICRO_FLOOR_REFRESH_S = 6 * 3600   # Kalshi's full record since MICRO_EPOCH is read again this often (not every scan)
MICRO_SETTLE_EVERY_S = 600   # settlements of unsettled micro positions are asked for at most this often
MICRO_UNSETTLED_MAX_S = 14 * 86400   # a micro position Kalshi never lists as settled after this long is closed
                                     # with no payout (worst case), so the settlement query never keeps growing
_micro_settle_t = 0.0
_micro_err_logged = ("", 0.0)  # last ledger error logged and when
MICRO_GONE_S = 3600          # an open micro order Kalshi has no trace of after this long was never created


def micro_orders_from_kalshi(k, since_ts):
    """Our micro orders as Kalshi has them (any status), normalized for micro.py. delta: YES-signed contracts per
    filled contract (0 if the side can't be read: no payout is ever credited for it)."""
    out = []
    for o in k.paged("/portfolio/orders", "orders", {"limit": 200, "min_ts": int(since_ts)}):
        c = o.get("client_order_id")
        if not micro.is_micro_coid(c):
            continue
        side, action = str(o.get("side") or "").lower(), str(o.get("action") or "").lower()
        if side in ("bid", "ask") and not action:   # events API (how micro orders are sent): bid buys YES,
            side, action = ("yes" if side == "bid" else "no"), "buy"   # ask sells YES, i.e. buys NO
        delta = 0
        if side in ("yes", "no") and action in ("buy", "sell"):
            delta = 1 if (side == "yes") == (action == "buy") else -1
        if action == "sell":
            price = 0                     # a sale only takes money back out of a micro position
        elif side in ("yes", "no") and cents(o, f"{side}_price"):
            price = cents(o, f"{side}_price")
        else:                             # side unreadable: the larger price (fail safe)
            prices = [p for p in (cents(o, "no_price"), cents(o, "yes_price")) if p]
            price = max(prices) if prices else 100
        out.append({"coid": c, "status": str(o.get("status") or ""), "filled": int(num(o, "fill_count")),
                    "remaining": int(num(o, "remaining_count")), "price_c": price,
                    "ticker": str(o.get("ticker") or ""), "delta": delta})
    return out


def micro_settlements(k, since_ts):
    """{ticker: {"result", "yes", "no"}} from Kalshi's settlements of our account since since_ts."""
    out = {}
    for x in k.paged("/portfolio/settlements", "settlements", {"limit": 200, "min_ts": int(since_ts)}):
        t = str(x.get("ticker") or "")
        if t:
            out[t] = {"result": str(x.get("market_result") or "").lower(),
                      "yes": int(num(x, "yes_count")), "no": int(num(x, "no_count"))}
    return out


def micro_load(k, ctx):
    """Sets ctx.micro_base and ctx.micro_idea_base (used cents, see micro.py) or leaves them None with
    ctx.micro_error.
    * Open micro orders are reconciled with Kalshi: one with a terminal status (micro.TERMINAL: canceled, executed)
      gets a "final" line with its filled cost, which frees its unfilled part; any other status keeps it open at
      full cost. An open intent or uncertain order (never confirmed "sent") more than MICRO_GONE_S old that Kalshi
      has no trace of never existed: "final" with nothing filled. A "sent" order stays open until Kalshi closes it.
      Kalshi is asked only for orders since the oldest open one, and only while some are open.
    * Unsettled micro positions are checked against Kalshi's settlements (at most every MICRO_SETTLE_EVERY_S); a
      settled ticker gets a "settle" line per idea with the payout of what micro orders still hold.
    * Kalshi's own record since micro.MICRO_EPOCH (orders and settlements) gives a second count, read once per
      MICRO_FLOOR_REFRESH_S, not every scan; the larger of the two counts, in total and per idea.
    Nothing is read while MICRO_ENABLED is off (micro orders are blocked anyway)."""
    global _micro_kalshi_floor, _micro_settle_t
    if not micro.MICRO_ENABLED:
        ctx.micro_error = "MICRO_ENABLED is off"
        return
    fee = lambda n, p: fee_cents(n, p, TAKER_FEE_RATE)   # noqa: E731
    try:
        lines = micro.read_ledger(MICRO_LEDGER)
        u = micro.usage(lines)
        open_ = u["open"]
        now = time.time()
        if _micro_kalshi_floor is None or now - _micro_kalshi_floor["t"] > MICRO_FLOOR_REFRESH_S:
            seen = micro_orders_from_kalshi(k, micro.MICRO_EPOCH)
            _micro_kalshi_floor = dict(micro.kalshi_used(seen, micro_settlements(k, micro.MICRO_EPOCH), fee), t=now)
        elif open_:
            seen = micro_orders_from_kalshi(k, min(float(o.get("t") or 0) for o in open_.values()) - 60)
        else:
            seen = []
        changed = False
        if open_:
            by_coid = {o["coid"]: o for o in seen}
            for c, o in open_.items():
                ko = by_coid.get(c)
                if ko and ko["status"] in micro.TERMINAL:
                    p = o.get("price_c") or ko["price_c"]
                    micro.append(MICRO_LEDGER, {"ev": "final", "coid": c, "status": ko["status"],
                                                "filled": ko["filled"], "filled_c": ko["filled"] * p + fee(ko["filled"], p)})
                    changed = True
                elif not ko and not o.get("sent") and now - float(o.get("t") or 0) > MICRO_GONE_S:
                    micro.append(MICRO_LEDGER, {"ev": "final", "coid": c, "status": "not_in_kalshi",
                                                "filled": 0, "filled_c": 0})
                    changed = True
            if changed:
                u = micro.usage(micro.read_ledger(MICRO_LEDGER))
        unsettled = {key: g for key, g in u["groups"].items() if g["payout_c"] is None and g["spent_c"] > 0}
        for (idea, t), g in sorted(unsettled.items()):   # nothing left to settle, or never listed: no payout
            why = "flat" if g["held"] == 0 else "no_settlement" if now - float(g["t"] or 0) > MICRO_UNSETTLED_MAX_S else ""
            if why:
                micro.append(MICRO_LEDGER, {"ev": "settle", "idea": idea, "ticker": t, "result": why,
                                            "held": g["held"], "payout_c": 0})
                changed = True
        if changed:
            u = micro.usage(micro.read_ledger(MICRO_LEDGER))
            unsettled = {key: g for key, g in u["groups"].items() if g["payout_c"] is None and g["spent_c"] > 0}
        if unsettled and now - _micro_settle_t > MICRO_SETTLE_EVERY_S:
            _micro_settle_t = now
            sett = micro_settlements(k, min(float(g["t"] or 0) for g in unsettled.values()) - 60)
            counts = {t: {"yes": x["yes"], "no": x["no"]} for t, x in sett.items()}
            for (idea, t), g in sorted(unsettled.items()):
                if t in sett:
                    micro.append(MICRO_LEDGER, {"ev": "settle", "idea": idea, "ticker": t,
                                                "result": sett[t]["result"], "held": g["held"],
                                                "payout_c": micro.payout_c(g["held"], sett[t]["result"], counts[t])})
                    changed = True
            if changed:
                u = micro.usage(micro.read_ledger(MICRO_LEDGER))
        fl = _micro_kalshi_floor
        ctx.micro_base = max(u["total"], fl["total"])
        ctx.micro_idea_base = {i: max(u["ideas"].get(i, 0), fl["ideas"].get(i, 0))
                               for i in set(u["ideas"]) | set(fl["ideas"])}
        ctx.micro_error = ""
    except Exception as e:
        global _micro_err_logged
        ctx.micro_base, ctx.micro_error = None, f"micro ledger: {type(e).__name__}: {str(e)[:80]}"
        last_msg, last_t = _micro_err_logged
        if ctx.micro_error != last_msg or time.time() - last_t > 3600:   # one alert row an hour, not every scan
            log(["micro_block", "", "", "", "", "", ctx.micro_error])
            _micro_err_logged = (ctx.micro_error, time.time())


class ComplianceBlock(RuntimeError):
    """Kalshi refused a new order because of location or account region (HTTP 403), or a block from
    an earlier refusal is still in place. Never retried. A RuntimeError, so every caller that already
    logs order errors keeps working."""


class OrderForbidden(RuntimeError):
    """Kalshi refused a new order with a 403 whose code is not a location refusal (Kalshi: "other 403
    causes keep their own codes"). Not retried; that market is skipped for a day."""


class OrderRejected(RuntimeError):
    """Kalshi answered a new order with a definite 4xx refusal (not 403, 408, 409 or 429): it was not created.
    A RuntimeError, so callers handle it like before; K-MICRO marks the order "rejected" in its ledger.
    409 is left out on purpose: a duplicate client_order_id may mean the order does exist."""


class OrderUncertain(RuntimeError):
    """A new order got no clear answer (timeout, dropped connection, 408 or 5xx): Kalshi may or may not
    have created it. Never resent; the market is treated as held until any such order has expired."""


# Words Kalshi's location refusals use. Their code is "a sentence describing the restriction, with
# underscores in place of spaces" and can change, so the shape of the code counts too (see classify_403).
LOCATION_WORDS = ("not_currently_allowed", "not currently allowed", "not allowed in", "not available in",
                  "location", "region", "jurisdiction", "geoloc", "geofenc", "geo_", "restricted_in",
                  "restricted in")


def classify_403(text):
    """'location' or 'other' for a 403 on a new order. Location when the code or message uses location
    words, when the code reads like a sentence (capital letter, spaces or a full stop: Kalshi's location
    style), or when the answer can't be read at all (fail closed). 'other' only for an ordinary
    lower case code such as forbidden or insufficient_permissions."""
    try:
        err = (json.loads(text or "{}") or {}).get("error") or {}
        code, message = str(err.get("code") or ""), str(err.get("message") or "")
    except (ValueError, AttributeError):
        return "location"
    blob = (code + " " + message).lower()
    if any(w in blob for w in LOCATION_WORDS):
        return "location"
    if not code:
        return "location"
    if code[:1].isupper() or code.endswith(".") or " " in code or code.count("_") >= 5:
        return "location"
    return "other"


def location_blocked():
    return os.path.exists(LOCATION_FLAG)


def is_order_create(method, path):
    return method == "POST" and path.startswith("/portfolio") and "orders" in path


def set_location_block(reason):
    """Record a location refusal: the flag file, one LOCATION_BLOCK log row (alerted at the next
    sync) and, when KAPP_ALERT_OUTBOX is set and writable, an alert file right away."""
    if location_blocked():
        return False
    stamp = now().isoformat(timespec="seconds")
    with open(LOCATION_FLAG, "w") as f:
        f.write(f"{stamp} {reason[:300]}\n")
    log(["LOCATION_BLOCK", "", "", "", "", "", reason[:200]])
    if ALERT_OUTBOX:
        try:
            with open(os.path.join(ALERT_OUTBOX, f"location-{int(time.time())}.md"), "w") as f:
                f.write("Kapp engine alert: Kalshi refused an order because of location\n\n"
                        f"{stamp} UTC. New orders are blocked until LOCATION_BLOCKED.flag is deleted.\n\n"
                        f"Kalshi said: {reason[:300]}\n")
        except OSError:
            pass                       # the sync alert still goes out
    return True


class Kapp:
    def __init__(self, key_id, key_path):
        self.key_id = key_id
        pem = endpoints.env("K_PRIVATE_KEY", "PRIVATE_KEY")
        key_path = os.environ.get("K_PRIVATE_KEY_FILE") or key_path   # Oracle: a root-owned file, not env text
        if pem:
            data = pem.strip().encode() + b"\n"
        else:
            with open(key_path, "rb") as f:
                data = f.read()
        self.key = serialization.load_pem_private_key(data, password=None)
        self.s = requests.Session()

    def _headers(self, method, path):
        ts = str(int(time.time() * 1000))
        msg = (ts + method + path.split("?")[0]).encode()
        sig = self.key.sign(
            msg,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        return {
            endpoints.HEADER + "KEY": self.key_id,
            endpoints.HEADER + "TIMESTAMP": ts,
            endpoints.HEADER + "SIGNATURE": base64.b64encode(sig).decode(),
            "Content-Type": "application/json",
        }

    def req(self, method, path, params=None, body=None):
        if method in ("POST", "PUT") and path.startswith("/portfolio") and "orders" in path and not lease_ok():
            raise RuntimeError(f"production lease not held by {HOST_ID or '?'}: order not sent")
        new_order = is_order_create(method, path)
        reduce_only = bool((body or {}).get("reduce_only"))     # Kalshi exempts these from location checks
        if new_order and not reduce_only and location_blocked():
            raise ComplianceBlock("location block in place: order not sent "
                                  "(check Kalshi, then delete LOCATION_BLOCKED.flag)")
        full = API + path
        ticker = (body or {}).get("ticker", "")
        for attempt in range(4):
            try:
                r = self.s.request(method, BASE + full, params=params,
                                   data=json.dumps(body) if body else None,
                                   headers=self._headers(method, full), timeout=20)
            except requests.RequestException as e:
                if not new_order:
                    raise
                # timeout or dropped connection: Kalshi may have created the order. Never resend it.
                # (an amend only moves an existing order's expiry: renew_order logs amend_uncertain, no alert)
                if not path.endswith("/amend"):
                    log(["ORDER_UNCERTAIN", ticker, "", "", "", "", f"{path}: {type(e).__name__}: {str(e)[:120]}"])
                raise OrderUncertain(f"{method} {path}: no answer ({type(e).__name__}), not resent")
            if new_order and r.status_code == 403 and not reduce_only:
                msg = f"{method} {path} -> 403: {r.text[:300]}"
                if classify_403(r.text) == "location":
                    set_location_block(msg)
                    raise ComplianceBlock(msg)
                log(["ORDER_FORBIDDEN", ticker, "", "", "", "", msg[:200]])
                raise OrderForbidden(msg)
            if new_order and (r.status_code == 408 or r.status_code >= 500):
                # Kalshi: a 408 or 5xx doesn't say whether the order was created (a 503 can also mean
                # its location check could not finish). Never resend it blindly.
                if not path.endswith("/amend"):
                    log(["ORDER_UNCERTAIN", ticker, "", "", "", "", f"{path} -> {r.status_code}: {r.text[:120]}"])
                raise OrderUncertain(f"{method} {path} -> {r.status_code} (not resent): {r.text[:300]}")
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            if new_order and 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429):
                raise OrderRejected(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
            if r.status_code >= 400:
                raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
            return r.json() if r.text else {}
        raise RuntimeError(f"{method} {path} kept failing")

    def paged(self, path, key, params):
        params = dict(params)
        while True:
            data = self.req("GET", path, params=params)
            for item in data.get(key, []):
                yield item
            cur = data.get("cursor")
            if not cur:
                break
            params["cursor"] = cur


# ---------------------------------------------------------------- helpers
def cents(m, field):
    """Read a price in cents whether the API gives cents or dollar strings."""
    v = m.get(field)
    if v is not None:
        if isinstance(v, str) and "." in v:      # some endpoints send dollars in the plain field
            return int(round(float(v) * 100))
        return int(float(v))
    d = m.get(field + "_dollars")
    if d is not None:
        return int(round(float(d) * 100))
    return None


def num(m, field):
    """Read a count that may come as an int or a fixed point string (_fp)."""
    for k in (field, field + "_fp"):
        v = m.get(k)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return 0.0


MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
DATE_CODE = re.compile(r"-(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})")


def ticker_date(ticker):
    hit = DATE_CODE.search(ticker or "")
    if not hit:
        return None
    yy, mon, dd = hit.groups()
    try:
        return dt.date(2000 + int(yy), MONTHS[mon], int(dd))
    except ValueError:
        return None


EXTRA_BLOCKED = set()     # series blocked by results, sent by GitHub in remote mode
EXTRA_TYPE_STATS = {}     # results per market type, sent by GitHub in remote mode


def event_already_happened(ticker):
    """True if the ticker's date code (e.g. -26NOV29) is before today (US Eastern).
    Those markets wait for settlement and someone usually knows the answer."""
    hit = DATE_CODE.search(ticker)
    if not hit:
        return False
    yy, mon, dd = hit.groups()
    try:
        day = dt.date(2000 + int(yy), MONTHS[mon], int(dd))
    except ValueError:
        return False
    today_et = now().astimezone(ET).date()
    return day < today_et


GAME_CODE = re.compile(r"^\d{2}[A-Z]{3}\d{2}([A-Z]{4,})$")


def event_tag(ticker, yes_c):
    """Weather middle brackets get their own slot per event: NO on a tail and NO on a middle
    bracket can't both lose on a bracket ladder (only one bracket wins)."""
    if ticker.startswith(WEATHER_PREFIXES) and yes_c >= edges.WEATHER_MID_C:
        return "|mid"
    return ""


def game_key(ticker, event_ticker=None):
    """Group markets about the same real world game, across series.
    KXNFLTD-26NOV30CARTB-... and KXNFLFIRSTTD-26NOV30CARTB-... -> 26NOV30CARTB."""
    parts = ticker.split("-")
    if len(parts) >= 2 and GAME_CODE.match(parts[1]):
        return parts[1]
    return event_ticker or ticker.rsplit("-", 1)[0]


SETTLE_FIELDS = ["settled_time", "ticker", "result", "yes_count", "no_count",
                 "cost_c", "revenue_c", "fee_c", "profit_c", "outcome"]


def money_c(d, field):
    """Cents from an int field, or from field_dollars."""
    if d.get(field) is not None and not isinstance(d.get(field), str):
        return int(d[field])
    v = d.get(field + "_dollars", d.get(field))
    try:
        return int(round(float(v) * 100)) if isinstance(v, str) else int(v or 0)
    except (TypeError, ValueError):
        return 0


def fetch_settlements(k, days=14):
    since = int((now() - dt.timedelta(days=days)).timestamp())
    rows = []
    for st in k.paged("/portfolio/settlements", "settlements", {"limit": 200, "min_ts": since}):
        cost = money_c(st, "yes_total_cost") + money_c(st, "no_total_cost")
        rev = money_c(st, "revenue")
        fee = money_c(st, "fee_cost")
        profit = rev - cost - fee
        rows.append({
            "settled_time": st.get("settled_time", ""),
            "ticker": st.get("ticker", ""),
            "result": st.get("market_result", ""),
            "yes_count": num(st, "yes_count"),
            "no_count": num(st, "no_count"),
            "cost_c": cost, "revenue_c": rev, "fee_c": fee, "profit_c": profit,
            "outcome": "win" if profit > 0 else "loss",
        })
    return rows


def merge_settlements(path, rows):
    """Add new settlement rows to the CSV, skipping ones already saved."""
    seen = set()
    if os.path.exists(path):
        with open(path) as f:
            for r in csv.DictReader(f):
                seen.add((r["ticker"], r["settled_time"]))
    new = [r for r in rows if (r["ticker"], r["settled_time"]) not in seen]
    if not new:
        return 0
    write_header = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SETTLE_FIELDS)
        if write_header:
            w.writeheader()
        for r in sorted(new, key=lambda r: r["settled_time"]):
            w.writerow({k2: r.get(k2, "") for k2 in SETTLE_FIELDS})
    return len(new)


def fee_cents(count, price_c, rate=None):
    """Kapp fee for one order, rounded up to the cent per order (as Kapp does). One formula,
    shared with the risk gate (risk.fee_cents)."""
    return risk.fee_cents(count, price_c, MAKER_FEE_RATE if rate is None else rate)


def parse_ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def now():
    return dt.datetime.now(dt.timezone.utc)


def series_of(ticker):
    return ticker.split("-")[0]


def log(row):
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "action", "ticker", "no_price_c", "count",
                        "cost_usd", "net_return", "note"])
        w.writerow([now().isoformat(timespec="seconds")] + row)
    print(" | ".join(str(x) for x in row))


def _read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return None


def _write_json(path, d):
    tmp = path + ".tmp"                    # atomic: a crash mid write never leaves half a file
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, path)


class StateUnreadable(RuntimeError):
    """state.json is there but can't be read. Trading on an empty state would forget the drawdown
    peak, the day's start, our tickers and the fill clock, so the engine stops instead (R4)."""


STATE_UNREADABLE_MSG = ("state.json exists but cannot be read: NO new orders until a coordinated restart "
                        "restores it from the repo copy")


def load_state(with_cache=False):
    """The engine's state. with_cache (the scan only) adds the caches from CACHE_FILE; a cache
    still inside an old state.json wins, so nothing is lost the first time after an update.
    No file yet: an empty state (the server's restore merges the saved one). A file that can't be
    read: StateUnreadable, never an empty state (fail closed, R4)."""
    st = _read_json(STATE_FILE)
    if st is None:
        if os.path.exists(STATE_FILE):
            raise StateUnreadable(STATE_UNREADABLE_MSG)
        st = {"peak_equity_c": 0}
    if with_cache:
        cache = _read_json(CACHE_FILE) or {}
        for key in CACHE_KEYS:
            if key not in st and isinstance(cache.get(key), dict):
                st[key] = cache[key]
    return st


def save_state(st, cache=False):
    """Write the state without the caches (they never go to GitHub). cache=True, once per scan,
    also writes the caches to CACHE_FILE."""
    _write_json(STATE_FILE, {k: v for k, v in st.items() if k not in CACHE_KEYS})
    if cache and any(k in st for k in CACHE_KEYS):
        _write_json(CACHE_FILE, {k: st[k] for k in CACHE_KEYS if k in st})


def _snap(st, keys):
    """A cheap fingerprint of some state keys, to write the state only when they changed."""
    return json.dumps([st.get(k) for k in keys], sort_keys=True, default=str)


# Written at once when they change (K18), not only at the end of the scan, so a killed process
# (SIGKILL, out of memory) can't lower the base of the 30% pause or of the daily stop.
PEAK_KEYS = ("peak_equity_c", "dd_peak_c", "dd_peak_since")
DAY_KEYS = ("day", "day_start_equity_c", "day_stopped")
FILL_KEYS = ("fills_ts", "fills_pending", "fills_done")


# ---------------------------------------------------------------- core logic
_warned = set()


def _warn_once(key, text):
    """One log row per process for a condition that would repeat every scan."""
    if key not in _warned:
        _warned.add(key)
        log(["warn", "", "", "", "", "", text])


def _dollars_first_c(bal, field):
    """Cents from field_dollars (Kalshi's fixed point string) or else the old integer field;
    None if neither can be read."""
    v = bal.get(field + "_dollars")
    if v not in (None, ""):
        try:
            return int(round(float(v) * 100))
        except (TypeError, ValueError):
            pass
    v = bal.get(field)
    if v is not None:
        try:
            return int(v)
        except (TypeError, ValueError):
            pass
    return None


def portfolio_value_c(bal):
    """Value of the open positions in cents. portfolio_value (integer) is deprecated by Kalshi
    (changelog of Dec 3 2026): read portfolio_value_dollars first."""
    return _dollars_first_c(bal, "portfolio_value")


def account_snapshot(k):
    bal = k.req("GET", "/portfolio/balance")
    cash = _dollars_first_c(bal, "balance")
    if cash is None:                      # never silent: a cash of 0 shrinks every limit's base
        cash = 0
        _warn_once("cash_unreadable", "balance has no balance_dollars nor balance: cash read as 0")
    positions = [p for p in k.paged("/portfolio/positions", "market_positions",
                                    {"limit": 200})
                 if num(p, "position") != 0]       # Kapp may send position_fp (fractional) only
    exposure = sum(abs(money_c(p, "market_exposure")) for p in positions)
    value = portfolio_value_c(bal)
    if value is None:                      # never silent: limits measured at cost need a look
        equity = cash + exposure
        _warn_once("equity_at_cost", "balance has no portfolio_value_dollars nor portfolio_value: "
                                     "equity measured as cash + positions at cost")
    else:
        equity = value + cash
    resting = list(k.paged("/portfolio/orders", "orders",
                           {"status": "resting", "limit": 200}))
    return cash, equity, positions, resting


def order_arm(ticker):
    """K-ADV arm of a ticker: "amend" or "control" by a stable hash, "" while renewing is off."""
    if AMEND_RENEW_PCT <= 0:
        return ""
    import hashlib
    h = int(hashlib.sha256(str(ticker).encode()).hexdigest()[:8], 16) % 100
    return "amend" if h < AMEND_RENEW_PCT else "control"


def order_expiry(o):
    """The expiry Kalshi holds for a resting order (an amend moves it; created_time stays)."""
    v = o.get("expiration_time")
    if v in (None, "", 0):
        return None
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            return dt.datetime.fromtimestamp(int(v), dt.timezone.utc)
        return parse_ts(str(v))
    except (ValueError, TypeError, OverflowError):
        return None


def cancel_stale(k, resting):
    keep = []
    for o in resting:
        age_h = (now() - parse_ts(o["created_time"])).total_seconds() / 3600
        exp = order_expiry(o) if order_arm(o.get("ticker")) == "amend" else None
        if age_h > STALE_ORDER_HOURS and exp is not None and exp > now():
            keep.append(o)                 # amend arm: renewed, alive until its own expiry
            continue
        if age_h > STALE_ORDER_HOURS:
            if DRY_RUN:
                log(["would_cancel", o["ticker"], cents(o, "no_price"), "", "", "", "stale"])
            else:
                k.req("DELETE", f"/portfolio/events/orders/{o['order_id']}",
                      params={"market_ticker": o["ticker"]})
                log(["cancel", o["ticker"], cents(o, "no_price"), "", "", "", "stale"])
        else:
            keep.append(o)
    return keep


WEATHER_MAX_VOLUME_24H = 2000   # busy weather markets lose: 2000+ contracts a day -2.7% (both halves); sweep best at 2000
WEATHER_PREFIXES = rules.WEATHER_PREFIXES
GUARD_MOVE_C = 2        # pull a resting order once YES has risen this much since we posted it
ROSE_SINCE_OPEN_C = 3   # skip markets whose YES is more than this above its first hour's price


def opening_mid(k, m, st):
    """YES mid in the market's first hour of trading (cached per ticker)."""
    t = m.get("ticker", "")
    cache = st.setdefault("open_mid", {})
    if t in cache:
        return cache[t]
    try:
        o = parse_ts(m["open_time"])
    except (KeyError, ValueError):
        return None
    try:
        cs = k.req("GET", f"/series/{series_of(t)}/markets/{t}/candlesticks",
                   params={"start_ts": int(o.timestamp()), "end_ts": int(o.timestamp()) + 6 * 3600,
                           "period_interval": 60}).get("candlesticks", [])
    except Exception:
        return None
    val = None
    for c in cs:
        b, a = c.get("yes_bid") or {}, c.get("yes_ask") or {}
        yb, ya = cents(b, "close") if b else None, cents(a, "close") if a else None
        if yb and ya and ya > yb:
            val = (yb + ya) / 2
            break
    if val is None and now() < o + dt.timedelta(hours=6):
        return None                        # first hours not traded yet: ask again next scan
    cache[t] = val
    if len(cache) > 3000:
        for old in list(cache)[:-3000]:
            cache.pop(old, None)
    return val


def mid_hours_ago(k, t, st, hours=6):
    """YES mid about `hours` ago from hourly candles (cached 30 minutes per ticker)."""
    cache = st.setdefault("mid_ago", {})
    hit = cache.get(t)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    end = int(time.time()) - hours * 3600
    val = None
    try:
        cs = k.req("GET", f"/series/{series_of(t)}/markets/{t}/candlesticks",
                   params={"start_ts": end - 2 * 3600, "end_ts": end, "period_interval": 60}).get("candlesticks", [])
        for c in cs:                                    # last full hour at or before the mark
            b, a = c.get("yes_bid") or {}, c.get("yes_ask") or {}
            yb, ya = cents(b, "close") if b else None, cents(a, "close") if a else None
            if yb and ya and ya > yb:
                val = (yb + ya) / 2
    except Exception:
        return None
    cache[t] = (time.time(), val)
    if len(cache) > 2000:
        for old in list(cache)[:-2000]:
            cache.pop(old, None)
    return val


BAND_SURGE_6H_C = 25     # band skips favorites whose YES jumped this much in 6 hours: those
                         # picks made about 0% (backtest -11%/-22%/-48% per $1 vs +40% for the rest)

LIVE_WATCH = None       # set by server.py: livewatch.LiveGuard.set_watch


def guard(k):
    """Every minute: pull our resting orders in markets where YES is climbing.
    Someone buying YES hard usually knows something (a forecast update, a reading, news),
    and a resting NO order is exactly what they fill against. Quote pulling is what real
    market makers do to avoid being picked off."""
    try:
        st = load_state()
    except StateUnreadable:
        return 0                          # the scan reports it and cancels our resting entries
    placed = st.get("placed_mid", {})
    mine = set(st.get("engine_tickers", []))
    try:
        resting = list(k.paged("/portfolio/orders", "orders", {"status": "resting", "limit": 200}))
    except Exception:
        return 0
    pulled = 0
    watch = {}
    for o in resting:
        t = o.get("ticker")
        if t in mine and placed.get(t) is not None:
            watch.setdefault(t, {"placed": placed[t], "orders": []})["orders"].append(o["order_id"])
    if LIVE_WATCH:
        try:
            LIVE_WATCH(watch)              # hand the list to the second-by-second guard
        except Exception:
            pass
    for o in resting:
        t = o.get("ticker")
        if t not in mine or placed.get(t) is None:
            continue
        try:
            m = k.req("GET", f"/markets/{t}").get("market", {})
        except Exception:
            continue
        yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
        if not yb or not ya:
            continue
        why = None
        if (yb + ya) / 2 - float(placed[t]) >= GUARD_MOVE_C:
            why = "guard: YES rising"
        else:
            mtype = edges.last_mtype(t, st)
            why = edges.in_news_window(mtype, series_of(t))
            if not why and mtype == "weather":
                seen = edges.same_day_reading_check(m, series_of(t), ticker_date(t), edges.weather_check.state)
                why = "guard: temperature heading in" if seen == "in_play" else None
        if why:
            if DRY_RUN:
                log(["would_cancel", t, cents(o, "no_price"), "", "", "", why])
            else:
                try:
                    k.req("DELETE", f"/portfolio/events/orders/{o['order_id']}", params={"market_ticker": t})
                    log(["cancel", t, cents(o, "no_price"), "", "", "", why])
                    pulled += 1
                except Exception:
                    pass
    return pulled


def raise_alarms(st):
    """Log STORM / MARKET_SHOCK once per day per cause; GitHub turns these into an email."""
    seen = st.setdefault("alarms_sent", {})
    today = now().date().isoformat()
    for city, event in list(edges.weather_check.storms.items()):
        key = f"storm:{city}:{event}:{today}"
        if key not in seen:
            log(["STORM", city, "", "", "", "", f"{event}: no new weather picks there while it lasts"])
            seen[key] = 1
    shock = edges.market_shock(edges.weather_check.state)
    if shock and f"shock:{today}" not in seen:
        log(["MARKET_SHOCK", "", "", "", "", "", shock])
        seen[f"shock:{today}"] = 1
    for old in [k2 for k2 in seen if not k2.endswith(today)]:
        seen.pop(old, None)


def watch_certain_no(m, st):
    """Log, once a day per market, same-day high-temperature markets where today's reading
    has already passed every YES value (so NO should win) and what NO costs right now.
    No picks: after 2 to 3 weeks the log shows whether buying NO there would have paid."""
    t = m["ticker"]
    seen = st.setdefault("certain_seen", {})
    day = now().date().isoformat()
    if seen.get(t) == day:
        _research_log("certain_v2", lambda: certain_v2_followup(m, st, day))
        return
    series = series_of(t)
    if edges.same_day_reading_check(m, series, ticker_date(t), edges.weather_check.state) != "certain_no":
        return
    seen[t] = day
    for old in list(seen)[:-400]:
        seen.pop(old, None)
    yb, ya = cents(m, "yes_bid") or 0, cents(m, "yes_ask")
    ys = edges.yes_values(m)
    row = {
        "time": now().isoformat(timespec="seconds"), "ticker": t, "yes_bid_c": yb, "yes_ask_c": ya or "",
        "no_ask_c": 100 - yb if yb is not None else "", "volume_24h": int(num(m, "volume_24h")),
        "high_so_far_f": edges.high_so_far(series, edges.weather_check.state),
        "yes_min_f": min(ys) if ys else "",
        "hours_to_close": round((parse_ts(m["close_time"]) - now()).total_seconds() / 3600, 1)}
    append_rows(CERTAIN_FILE, CERTAIN_FIELDS, [row])
    _research_log("certain_v2", lambda: certain_v2_row(m, st, row, "primera", day))


def _research_log(key, job):
    """Run a research log (log only). Any failure is one warn row per process, never more:
    the scan and every decision go on exactly as if the log did not exist."""
    try:
        job()
    except Exception as e:
        _warn_once("research_log:" + key, f"research log {key}: {type(e).__name__}: {str(e)[:120]}")


def certain_v2_row(m, st, base, event, day):
    """SK-1/SK-2: one certain_no_v2.csv row (base = the certain_no.csv columns already worked out)."""
    if not CERTAIN_V2_ON:
        return
    series = series_of(m["ticker"])
    cached = edges.metar_cached(series, edges.weather_check.state) or {}
    row = dict(base, tipo=event, yes_bid_size=num(m, "yes_bid_size"),
               low_so_far_f=cached.get("low") if cached.get("low") is not None else "",
               lluvia_in="", mercado_tipo=mercado_tipo(m))
    append_rows(CERTAIN_V2_FILE, CERTAIN_V2_FIELDS, [row])
    if event == "primera":
        track = st.setdefault("certain_v2_yb", {})
        track[m["ticker"]] = [day, base.get("yes_bid_c") or 0, 0]
        for old in list(track)[:-400]:
            track.pop(old, None)


def mercado_tipo(m):
    s = series_of(m.get("ticker", ""))
    if s.startswith("KXRAIN"):
        return "lluvia"
    if s.startswith(("KXHIGH", "KXLOW")) and m.get("strike_type") == "greater":
        return "mas_de_x"
    return "max" if s.startswith("KXHIGH") else "min" if s.startswith("KXLOW") else ""


def _certain_base(m, high=None):
    t = m["ticker"]
    yb, ya = cents(m, "yes_bid") or 0, cents(m, "yes_ask")
    ys = edges.yes_values(m)
    return {"time": now().isoformat(timespec="seconds"), "ticker": t, "yes_bid_c": yb, "yes_ask_c": ya or "",
            "no_ask_c": 100 - yb, "volume_24h": int(num(m, "volume_24h")),
            "high_so_far_f": "" if high is None else high, "yes_min_f": min(ys) if ys else "",
            "hours_to_close": round((parse_ts(m["close_time"]) - now()).total_seconds() / 3600, 1)}


def certain_v2_followup(m, st, day):
    """SK-1: a ticker logged as certain today whose YES bid goes from 0 to above 0 gets one
    "cambio_bid" row (once a day). Reads only the market row in hand."""
    if not CERTAIN_V2_ON:
        return
    track = st.setdefault("certain_v2_yb", {})
    rec = track.get(m["ticker"])
    if not rec or rec[0] != day or rec[2]:
        return
    yb = cents(m, "yes_bid") or 0
    if rec[1] == 0 and yb > 0:
        rec[2] = 1
        cached = edges.metar_cached(series_of(m["ticker"]), edges.weather_check.state) or {}
        certain_v2_row(m, st, _certain_base(m, cached.get("high")), "cambio_bid", day)
    rec[1] = yb


def watch_weather_control(m, st):
    """SK-1 control, log only: once a day per market, a same-day weather market the reading has NOT
    decided, with NO (100 - YES bid) at 90 to 97c. No fetches: the reading check below only reads
    the METAR cache the certain-no check filled moments before (non KXHIGH series never fetch)."""
    if not CERTAIN_V2_ON:
        return
    t = m["ticker"]
    day = now().date().isoformat()
    if (st.get("certain_seen") or {}).get(t) == day:
        return                                       # decided: it is a certain_no row, not a control
    seen = st.setdefault("certain_ctrl_seen", {})
    if seen.get(t) == day:
        return
    yb = cents(m, "yes_bid") or 0
    if not (CERTAIN_CTRL_NO[0] <= 100 - yb <= CERTAIN_CTRL_NO[1]):
        return
    series = series_of(t)
    sta = edges.station_for(series)
    tz = ZoneInfo(sta[2]) if sta else ET
    if ticker_date(t) != now().astimezone(tz).date():
        return
    if edges.same_day_reading_check(m, series, ticker_date(t), edges.weather_check.state) == "certain_no":
        return
    seen[t] = day
    for old in list(seen)[:-1500]:
        seen.pop(old, None)
    cached = edges.metar_cached(series, edges.weather_check.state) or {}
    certain_v2_row(m, st, _certain_base(m, cached.get("high")), "control", day)


def book_levels(book):
    """K-C3, log only: contracts within 3c of each side's best bid, read from "orderbook_fp" (or the
    old "orderbook"), and edges.yes_pressure's rule on that book (1 or 0)."""
    book = book or {}
    ob = book.get("orderbook_fp") or book.get("orderbook") or {}
    out = {}
    for name, side in (("yes", ob.get("yes") or ob.get("yes_dollars")), ("no", ob.get("no") or ob.get("no_dollars"))):
        lv = edges._levels(side)
        if lv:
            best = max(p for p, _ in lv)
            out[f"{name}_cerca"] = round(sum(q for p, q in lv if p >= best - 3), 2)
    out["marcado"] = int(edges.yes_pressure({"orderbook": ob}))
    return out


def k_c3_arm(ticker):
    """K-C3 label only ("salta" / "coloca"): the engine skips nothing because of it."""
    import hashlib
    return "salta" if int(hashlib.sha256(("K-C3|" + ticker).encode()).hexdigest()[:8], 16) % 100 < 50 \
        else "coloca"


def log_book_flag(st, t, price, book):
    """K-C3, log only: queue a book_flags.csv row for a weather candidate whose book was read, at most
    one every 30 min per ticker and flag value. Written by flush_book_flags once the scan's orders
    are sent (to fill order_id). No book read: no row. Nothing reads it to decide anything."""
    if not BOOK_FLAGS_ON or not book or not t.startswith(WEATHER_PREFIXES):
        return
    lv = book_levels(book)
    seen = st.setdefault("book_flags", {})
    key = f"{t}|{lv['marcado']}"
    nowt = time.time()
    if nowt - seen.get(key, 0) < BOOK_FLAGS_EVERY_S:
        return
    seen[key] = nowt
    for old in sorted(seen, key=lambda x: seen[x])[:-3000]:
        seen.pop(old, None)
    log_book_flag.pending.append(dict(lv, time=now().isoformat(timespec="seconds"), ticker=t,
                                      no_price_c=price, arm=k_c3_arm(t), _since=nowt - 1))


log_book_flag.pending = []


def flush_book_flags(st):
    """Write the queued K-C3 rows: order_id = an order of ours placed on that ticker since the row
    was queued (orders_open), else "skip"."""
    rows, log_book_flag.pending = log_book_flag.pending, []
    if not rows:
        return
    placed = {}
    for oid, info in (st.get("orders_open") or {}).items():
        try:
            placed.setdefault(info["ticker"], []).append((parse_ts(info["placed"]).timestamp(), oid))
        except (KeyError, TypeError, ValueError):
            continue
    for r in rows:
        mine = [oid for ts, oid in placed.get(r["ticker"], []) if ts >= r["_since"]]
        r["order_id"] = mine[-1] if mine else "skip"
    append_rows(BOOK_FLAGS_FILE, BOOK_FLAGS_FIELDS, rows)


def shadow_late_favorite(m, st, t0=None):
    """Shadow test, log only: a late near-certain favorite we would have bought YES on.
    Reads only the market row already in hand and the cached series category: no API calls,
    no orders, nothing added to the candidate list. Returns True when it logged a row."""
    if not SHADOW_LF_ON:
        return False
    t0 = t0 or now()
    started = st.setdefault("shadow_lf_started", t0.timestamp())   # clock starts at the first scan
    if t0.timestamp() - started > SHADOW_LF_DAYS * 86400:
        if not st.get("shadow_lf_ended"):
            st["shadow_lf_ended"] = t0.timestamp()
            log(["note", "", "", "", "", "", f"shadow test of late favorites ended after {SHADOW_LF_DAYS} days"])
        return False                                     # two weeks done: stops by itself
    t = m.get("ticker", "")
    seen = st.setdefault("shadow_lf_seen", {})
    if t in seen:
        return False                                     # one row per market: the first chance
    yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
    if not yb or not ya or ya <= yb or ya - yb > SHADOW_LF_MAX_SPREAD:
        return False
    mid = (yb + ya) / 2
    if not (SHADOW_LF_YES[0] <= mid < SHADOW_LF_YES[1]):
        return False
    ends = [parse_ts(m["close_time"])]
    if m.get("expected_expiration_time"):
        try:
            ends.append(parse_ts(m["expected_expiration_time"]))
        except ValueError:
            pass
    hours_left = (min(ends) - t0).total_seconds() / 3600
    if not (SHADOW_LF_HOURS[0] <= hours_left <= SHADOW_LF_HOURS[1]):
        return False
    if num(m, "volume_24h") < SHADOW_LF_MIN_VOLUME:
        return False
    series = series_of(t)
    cat = ((st.get("series_cat") or {}).get(series) or {}).get("c", "") or "unknown"
    parts = t.split("-")
    if cat == "Sports" or (len(parts) >= 2 and GAME_CODE.match(parts[1])) \
            or any(w in series for w in SHADOW_LF_SPORT_WORDS):
        return False                                     # sports lost in the research
    seen[t] = int(t0.timestamp())
    for old in list(seen)[:-1500]:
        seen.pop(old, None)
    ask_size = num(m, "yes_ask_size")
    append_rows(SHADOW_LF_FILE, SHADOW_LF_FIELDS, [{
        "time": t0.isoformat(timespec="seconds"), "ticker": t, "series": series, "category": cat,
        "yes_bid_c": yb, "yes_ask_c": ya, "yes_mid": mid, "hours_left": round(hours_left, 2),
        "volume_24h": int(num(m, "volume_24h")), "would_pay_c": ya,
        "ends": min(ends).isoformat(timespec="seconds"),
        "yes_ask_size": ask_size, "yes_bid_size": num(m, "yes_bid_size"),
        "ask_depth_usd": round(ask_size * ya / 100, 2), "volume_total": num(m, "volume"),
        "open_interest": num(m, "open_interest")}])
    return True


def scan_note(st, t, yb, ya, vol, hours_left, decision, book=None):
    """Remember what a market in our price range looked like and what we decided. Logged
    when the decision changes, when the price changes (at most every 30 min) or every 2 h."""
    if not (t.startswith(WEATHER_PREFIXES) or edges.last_mtype(t, st) in SCANLOG_TYPES):
        return
    seen = st.setdefault("scanlog", {})
    nowt = time.time()
    last = seen.get(t)
    if last:
        changed = last[1] != decision
        moved = (last[2], last[3]) != (yb, ya) and nowt - last[0] >= 1800
        if not (changed or moved or nowt - last[0] >= 7200):
            return
    seen[t] = [nowt, decision, yb, ya]
    if len(seen) > 3000:
        for old in sorted(seen, key=lambda x: seen[x][0])[:500]:
            seen.pop(old, None)
    f = edges.book_features(book) if book else {}
    scan_note.rows.append({"time": now().isoformat(timespec="seconds"), "ticker": t, "yes_bid_c": yb,
                           "yes_ask_c": ya, "volume_24h": int(vol or 0),
                           "hours_left": round(hours_left, 1) if hours_left is not None else "",
                           "decision": decision, "yes_depth3": f.get("book_yes_top3", ""),
                           "no_depth3": f.get("book_no_top3", "")})


scan_note.rows = []


def track_orders(k, st, resting, limit=20):
    """For every order we posted that is no longer resting: did it fill, and how many trades
    happened at our price while it waited? Shows how close the backtest's fill rule is."""
    open_ = st.setdefault("orders_open", {})
    live = {o.get("order_id") for o in resting}
    rows, arm_rows = [], []
    for oid in [o for o in list(open_) if o not in live][:limit]:
        info = open_.pop(oid)
        try:
            o = k.req("GET", f"/portfolio/orders/{oid}").get("order", {})
        except Exception:
            o = {}
        ended = o.get("last_update_time") or now().isoformat()
        try:
            a, b = parse_ts(info["placed"]), parse_ts(ended)
        except (ValueError, TypeError):
            a = b = now()
        yes_ask = 100 - info["price"]
        touch = through = 0
        tc, first = 0.0, ""
        try:
            for tr in k.paged("/markets/trades", "trades", {"ticker": info["ticker"], "limit": 1000,
                                                             "min_ts": int(a.timestamp()),
                                                             "max_ts": int(b.timestamp()) + 1}):
                side = tr.get("taker_outcome_side") or tr.get("taker_side")
                yp = cents(tr, "yes_price")
                if side != "yes" or yp is None or yp < yes_ask:
                    continue
                touch += 1
                tc += num(tr, "count")
                through += yp > yes_ask
                m = (parse_ts(tr["created_time"]) - a).total_seconds() / 60
                first = round(m, 1) if first == "" or m < first else first
        except Exception:
            pass
        rows.append({"order_id": oid, "ticker": info["ticker"], "placed": info["placed"], "ended": ended,
                     "no_price_c": info["price"], "count": info["count"],
                     "filled": num(o, "fill_count") if o else "", "status": o.get("status", "unknown"),
                     "touch_trades": touch, "through_trades": through, "touch_contracts": round(tc, 2),
                     "first_touch_min": first})
        if info.get("arm"):
            arm_rows.append({"order_id": oid, "ticker": info["ticker"], "placed": info["placed"],
                             "ended": ended, "arm": info["arm"], "renewals": info.get("renewals", 0)})
    for oid in list(open_)[:-400]:
        open_.pop(oid, None)
    append_rows(ORDERS_FILE, ORDERS_FIELDS, rows)
    append_rows(ARMS_FILE, ARMS_FIELDS, arm_rows)
    log_queue(k, st, resting)


def log_queue(k, st, resting):
    """Every 10 minutes: where each resting order of ours stands in its price level's queue."""
    if not resting or time.time() - st.get("queue_logged", 0) < 600:
        return
    st["queue_logged"] = time.time()
    tickers = sorted({o.get("ticker") for o in resting if o.get("ticker")})
    when = now().isoformat(timespec="seconds")
    by_id = {o.get("order_id"): o.get("ticker") for o in resting}
    for i in range(0, len(tickers), 50):              # the endpoint takes 50 markets per call
        try:
            r = k.req("GET", "/portfolio/orders/queue_positions",
                      params={"market_tickers": ",".join(tickers[i:i + 50])})
        except Exception as e:
            if not st.get("queue_err"):
                st["queue_err"] = 1
                log(["note", "", "", "", "", "", f"queue positions unavailable: {str(e)[:120]}"])
            return
        rows = [{"time": when, "order_id": q.get("order_id"),
                 "ticker": by_id.get(q.get("order_id"), q.get("market_ticker", "")),
                 "queue_position": q.get("queue_position", q.get("queue_position_fp", ""))}
                for q in (r.get("queue_positions") or [])]
        append_rows(QUEUE_FILE, QUEUE_FIELDS, rows)


def log_metar(st, get=None):
    """Once an hour, save new readings from every weather settlement station."""
    if time.time() - st.get("metar_logged", 0) < 3600:
        return
    st["metar_logged"] = time.time()
    get = get or (lambda url, params: requests.get(url, params=params, headers=edges.UA, timeout=20).json())
    ids = sorted(set(edges.STATION_ICAO.values()))
    obs = get(edges.METAR_URL, {"ids": ",".join(ids), "format": "json", "hours": 3})
    last = st.setdefault("metar_last", {})
    rows = []
    for o in sorted(obs if isinstance(obs, list) else [], key=lambda o: o.get("obsTime", 0)):
        sid, ot = o.get("icaoId"), o.get("obsTime")
        if not sid or ot is None or o.get("temp") is None or ot <= last.get(sid, 0):
            continue
        last[sid] = ot
        rows.append({"station": sid, "obs_time": dt.datetime.fromtimestamp(int(ot), dt.timezone.utc)
                     .isoformat(timespec="minutes"), "temp_c": o["temp"]})
    append_rows(METAR_FILE, METAR_FIELDS, rows)


def order_price(ticker, yes_mid, no_bid, no_ask):
    """Our resting NO price. Shared with the backtest so both price orders the same way."""
    if ticker.startswith(WEATHER_PREFIXES) and yes_mid < edges.WEATHER_MID_C:
        return no_bid                      # weather tails: join the best bid (year test: +4% on the
                                           # unseen half with cautious fills, smaller drop)
    if ticker.startswith(WEATHER_PREFIXES):
        return max(1, no_bid - 1)          # weather middles: rest 2c under the usual price; prices swing
                                           # hard in the afternoon and still fill (Dec 2026 sim: +8%/+3%/+12%)
    return no_bid + 1 if no_bid + 1 < no_ask else no_bid   # improve best NO bid by 1c, stay maker


def find_candidates(k, st=None, blocked=frozenset()):
    st = st if st is not None else {}
    _research_log("book_flags", lambda: flush_book_flags(st))   # rows left by a scan that sent no orders
    edges.weather_check.storms = {}
    edges.weather_check.kget = lambda path, params: k.req("GET", path, params=params)
    t0 = now()
    today_et = t0.astimezone(ET).date()
    params = {
        "status": "open", "limit": 1000, "mve_filter": "exclude",
        "min_close_ts": int((t0 + dt.timedelta(hours=MIN_HOURS_TO_CLOSE)).timestamp()),
        "max_close_ts": int((t0 + dt.timedelta(days=MAX_DAYS_TO_CLOSE)).timestamp()),
    }
    out = []
    stats = {"scanned": 0, "parlay": 0, "no_quotes": 0, "wide_spread": 0,
             "not_lowprob": 0, "low_volume": 0, "low_return": 0, "already_happened": 0,
             "passed": 0}
    sample = None
    news_times = []                        # when CPI, Fed, jobs numbers come out
    for m in k.paged("/markets", "markets", params):
        stats["scanned"] += 1
        if m["ticker"].startswith(rules.BIG_NEWS):
            for key in ("expected_expiration_time", "close_time"):
                if m.get(key):
                    try:
                        news_times.append(parse_ts(m[key]))
                        break
                    except ValueError:
                        pass
        if sample is None:
            sample = {key: m.get(key) for key in sorted(m) if "price" in key or "bid" in key
                      or "ask" in key or "volume" in key or key in ("ticker", "close_time")}
        t = m["ticker"]
        if t.startswith("KXMVE"):          # parlay style combos, skip
            stats["parlay"] += 1
            continue
        if event_already_happened(t):      # waiting for settlement, skip
            stats["already_happened"] += 1
            continue
        yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
        if t.startswith("KXHIGH"):
            try:
                watch_certain_no(m, st)        # log only: no picks (see watch_certain_no)
            except Exception:
                pass
        if t.startswith(WEATHER_PREFIXES):
            _research_log("certain_ctrl", lambda: watch_weather_control(m, st))   # log only (SK-1 control)
        try:
            if shadow_late_favorite(m, st, t0):      # log only: never ordered (see shadow_late_favorite)
                stats["shadow_late_fav"] = stats.get("shadow_late_fav", 0) + 1
        except Exception:
            pass
        if not yb or not ya or ya <= yb:
            stats["no_quotes"] += 1
            continue
        if ya - yb > MAX_SPREAD:
            stats["wide_spread"] += 1
            continue
        yes_mid = (yb + ya) / 2
        if not (YES_MIN <= yes_mid <= YES_MAX):
            stats["not_lowprob"] += 1
            continue
        try:
            hl0 = (parse_ts(m["close_time"]) - t0).total_seconds() / 3600
        except (KeyError, ValueError):
            hl0 = None

        def skip(why, _t=t, _yb=yb, _ya=ya, _m=m, _hl=hl0):
            stats[why] = stats.get(why, 0) + 1
            try:
                scan_note(st, _t, _yb, _ya, num(_m, "volume_24h"), _hl, why)
            except Exception:
                pass
        vol = num(m, "volume_24h")
        if vol < MIN_VOLUME_24H:
            skip("low_volume")
            continue
        weather_mid = t.startswith(WEATHER_PREFIXES) and yes_mid >= edges.WEATHER_MID_C
        if vol >= WEATHER_MAX_VOLUME_24H and t.startswith(WEATHER_PREFIXES) and not weather_mid:
            skip("weather_heavy_trading")
            continue                       # heavy trading on a weather market: someone knows (lost 10% in test)
        no_bid, no_ask = 100 - ya, 100 - yb
        price = order_price(t, yes_mid, no_bid, no_ask)
        # first pass without fees (most series charge makers nothing); the real fee
        # check comes below once the series' fee type is known. Assuming the fee here
        # wrongly threw out the cheapest weather picks.
        net = (100 - price) / price
        if net < MIN_NET_RETURN:
            skip("low_return")
            continue
        prev = cents(m, "previous_yes_bid") or cents(m, "previous_price")
        if prev and prev > 0 and yb - prev >= max(prev * MAX_RECENT_MOVE, RECENT_MOVE_MIN_C):
            skip("recent_move")   # fresh news, stay out
            continue
        # hours until it ends: the earlier of close and expected settlement
        # (game markets often close days after the game itself)
        ends = [parse_ts(m["close_time"])]
        if m.get("expected_expiration_time"):
            try:
                ends.append(parse_ts(m["expected_expiration_time"]))
            except ValueError:
                pass
        hours_left = (min(ends) - t0).total_seconds() / 3600
        days_left = (parse_ts(m["close_time"]) - t0).total_seconds() / 86400
        ok, reason = edges.check(m, yes_mid, ticker_date(t), today_et, st, blocked,
                                 fetch_category=lambda ser: k.req("GET", f"/series/{ser}")
                                 .get("series", {}),
                                 hours_left=hours_left, days_left=days_left)
        if not ok:
            skip(reason)
            continue
        if reason not in ("mid_no_ok", "sports_fav_ok") and edges.last_mtype(t, st) in rules.SHADOW_TAIL_TYPES and yes_mid <= 20:
            skip("shadow_test")            # tail on test: logged with its price, not bought
            continue
        if (reason == "mid_no_ok" and not rules.MID_NO_ON) or (weather_mid and not rules.WEATHER_MIDDLES_ON):
            skip("shadow_test")            # paused rule: logged with its price, not bought
            continue
        if rules.WEATHER_TAILS_ONLY and (weather_mid or not t.startswith(WEATHER_PREFIXES)):
            skip("weather_tails_only")     # only weather tails are bought for now
            continue
        # Losses have this in common: YES climbed from where the market opened to our price
        # (1,300 such picks were priced about right: no edge). Skip markets that rose to us.
        first = opening_mid(k, m, st)
        mid_band = weather_mid or rules.cheap_no(edges.last_mtype(t, st), yes_mid, series_of(t))
        if first is not None and yes_mid - first > ROSE_SINCE_OPEN_C and not mid_band:
            skip("rose_since_open")
            continue
        if mid_band and not weather_mid and rules.mid_no(edges.last_mtype(t, st), yes_mid):
            ago = mid_hours_ago(k, t, st, 6)
            if ago is not None and yes_mid - ago >= BAND_SURGE_6H_C:
                skip("band_surged_6h")      # the favorite just got much stronger: informed money
                continue
        mtype_now = edges.last_mtype(t, st)
        quiet = edges.in_news_window(mtype_now, series_of(t))
        if quiet:
            skip(quiet)      # new information landing: stand aside
            continue
        try:
            book = k.req("GET", f"/markets/{t}/orderbook")
        except Exception:
            book = None
        _research_log("book_flags", lambda: log_book_flag(st, t, price, book))   # log only (K-C3)
        if book and edges.yes_pressure(book):
            skip("yes_pressure")
            continue
        # now that the series' real fee type is known, redo the profit math with it
        rate = edges.maker_fee_rate(series_of(t), st)
        fee_per = fee_cents(1, price, rate)
        net = (100 - price - fee_per) / (price + fee_per)
        if net < MIN_NET_RETURN:
            skip("low_return")
            continue
        try:
            scan_note(st, t, yb, ya, vol, hours_left, "passed", book)
        except Exception:
            pass
        stats["passed"] += 1
        feats = {"mtype": mtype_now, "yes_mid": yes_mid, "spread": ya - yb, "hours_left": round(hours_left, 1),
                 "vol24": int(vol), "yes_move_24h": (yb - prev) if prev else "",
                 "yes_move_open": round(yes_mid - first, 1) if first is not None else ""}
        feats.update(edges.book_features(book))
        clv_info = st.pop("last_sports_match", None) if reason == "sports_ok" else None
        days = max((parse_ts(m["close_time"]) - t0).total_seconds() / 86400, 0.5)
        # rank by expected profit per dollar per day held (real fill backtest edge for this
        # kind of pick, divided by how long the money is locked), so when cash or the
        # 10-orders-a-run limit is tight the fastest, best paying picks go first.
        # The old score (payout / days) favoured pricier lowprobs, which lose more often.
        held_days = max(hours_left / 24 + (0.5 if mtype_now == "weather" else 0.125), 0.25)
        score = edges.expected_edge(mtype_now, yes_mid) / held_days + math.log10(vol + 10) * 1e-6
        out.append({"ticker": t, "event": m.get("event_ticker", t),
                    "shard": int(m.get("exchange_index", 0) or 0),
                    "game": game_key(t, m.get("event_ticker")),
                    "series": series_of(t), "price": price, "net": net, "fee_rate": rate,
                    "clv": clv_info,
                    "days": days, "score": score, "title": m.get("title", ""), "features": feats,
                    "market": {kk: m.get(kk) for kk in ("floor_strike", "cap_strike", "strike_type")},
                    "mtype": edges.last_mtype(t, st), "ends": min(ends), "reason": reason,
                    "yes_mid": yes_mid, "book": book})
    # stock and crypto picks that would still be open when big news drops: skip
    kept = []
    for c in out:
        if c["mtype"] in rules.NEWS_SENSITIVE and any(
                t0 < n <= c["ends"] + dt.timedelta(hours=1) for n in news_times):
            stats["news_release_ahead"] = stats.get("news_release_ahead", 0) + 1
            stats["passed"] -= 1
            continue
        kept.append(c)
    out = kept
    try:
        raise_alarms(st)
    except Exception:
        pass
    out.sort(key=lambda c: c["score"], reverse=True)
    report = {"time": now().isoformat(timespec="seconds"), "filters": stats,
              "top_candidates": [{k2: c[k2] for k2 in ("ticker", "price", "net", "days", "title")}
                                 for c in out[:10]],
              "sample_market_fields": sample}
    with open(os.path.join(DATA_DIR, "last_scan.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    print("Scan:", stats)
    rows, scan_note.rows = scan_note.rows, []
    append_rows(SCANLOG_FILE, SCANLOG_FIELDS, rows)
    find_candidates.last_stats = stats
    return out


def shard_balances(k, total_cash):
    """Cash per exchange shard. Kapp keeps separate balances per shard and
    API orders can only use the balance on the market's own shard."""
    out = {}
    for idx in range(4):
        try:
            b = k.req("GET", "/portfolio/balance", params={"exchange_index": idx})
            out[idx] = int(b.get("balance", 0) or 0)
        except Exception:
            pass
    if not out:
        out = {0: total_cash}
    return out


FILL_FIELDS = ["fill_time", "ticker", "no_paid_c", "mark_1h_c", "move_c"]
CLV_FIELDS = ["game_start", "ticker", "team", "yes_sold_c", "fair_at_pick_c", "fair_close_c", "clv_c"]
FILL_MARK_AFTER_H = 1


def append_rows(path, fields, rows):
    if not rows:
        return
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k2: r.get(k2, "") for k2 in fields})


def fill_record(f):
    """One fills.csv row from a Kalshi fill, in old or new field names. Prices and fee in cents."""
    def c(*names):
        for n in names:
            v = f.get(n)
            if v not in (None, ""):
                if n.endswith("_dollars") or isinstance(v, str) and "." in v:
                    x = round(float(v) * 100, 4)        # keep fractions of a cent (fees)
                    return int(x) if x == int(x) else x
                x = float(v)                            # never truncate a non whole number
                return int(x) if x == int(x) else x
        return ""
    taker = f.get("is_taker")
    return {"created_time": f.get("created_time") or "",
            "trade_id": str(f.get("trade_id") or f.get("fill_id") or ""),
            "order_id": str(f.get("order_id") or ""),
            "ticker": f.get("ticker") or f.get("market_ticker") or "",
            "side": str(f.get("side") or f.get("outcome_side") or "").lower(),
            "action": str(f.get("action") or "").lower(),
            "count": num(f, "count"),
            "yes_price_c": c("yes_price", "yes_price_dollars"),
            "no_price_c": c("no_price", "no_price_dollars"),
            "fee_c": c("fee_cost", "fee", "fees"),
            "is_taker": "" if taker is None else bool(taker)}


def _is_no_buy(f):
    """True for a fill that bought NO (what the engine does), in old or new field names."""
    side = str(f.get("side") or f.get("outcome_side") or "").lower()
    action = str(f.get("action") or "buy").lower()
    book = str(f.get("book_side") or "").lower()
    if side == "no" and action == "buy":
        return True
    if side in ("ask",) or book == "ask":
        return True
    return False


# One-time backfill of fills.csv (S-OPT-K2, Dec 2026): fills from before K-fiscal went live (Dec 7 04:01 UTC)
# were never written. A few pages per scan at the END of track_fills, a cursor kept in the state, the flag set
# only when the last page is read. Only fills.csv: picks, pending marks and fills_ts are never touched.
FILLS_BACKFILL_FROM = 1793491200          # 2026-11-01 00:00 UTC, before the first live order
FILLS_BACKFILL_PAGES = 5                  # at most this many pages of 200 per scan
FILLS_BACKFILL_SECONDS = 20               # and at most this long per scan
FILLS_BACKFILL_ERROR_EVERY_S = 1800       # an error is logged at most once per sync window


def backfill_all_fills(k, st, now_s=None):
    """Write older fills to fills.csv, a few pages per scan. Returns the rows written this call.
    Never raises: an error is logged (throttled) and the next scan resumes from the saved cursor."""
    if st.get("all_fills_backfilled"):
        return 0
    now_s = now_s or time.time()
    start = time.monotonic()
    rows = []
    try:
        for _ in range(FILLS_BACKFILL_PAGES):
            params = {"limit": 200, "min_ts": FILLS_BACKFILL_FROM}
            if st.get("fills_backfill_cursor"):
                params["cursor"] = st["fills_backfill_cursor"]
            data = k.req("GET", "/portfolio/fills", params=params) or {}
            page = [fill_record(f) for f in data.get("fills", [])]
            rows += [r for r in page if r["trade_id"]]
            cur = data.get("cursor")
            if not cur:
                st.pop("fills_backfill_cursor", None)
                st["all_fills_backfilled"] = True
                break
            st["fills_backfill_cursor"] = cur
            if time.monotonic() - start > FILLS_BACKFILL_SECONDS:
                break
    except Exception as e:
        last = st.get("fills_backfill_err_ts")
        if last is None or now_s - float(last) >= FILLS_BACKFILL_ERROR_EVERY_S:
            st["fills_backfill_err_ts"] = now_s
            log(["fills_backfill_error", "", "", "", "", "", f"{type(e).__name__}: {str(e)[:150]}"])
    append_rows(ALL_FILL_FILE, ALL_FILL_FIELDS, rows)   # same batch and ack as every other fills.csv row
    return len(rows)


def log_pick_v2(st, row):
    """SK-3, log only: picks.csv's row plus the newest METAR reading of the city's station at or
    before the fill, from the readings the engine already holds (high_so_far's cache and log_metar),
    and its age in minutes. Publication delay (a few minutes) is not subtracted. Not weather, or no
    reading held from before the fill: the three columns stay empty."""
    if not PICKS_V2_ON:
        return
    out = dict(row)
    icao = edges.STATION_ICAO.get(edges.city_of(series_of(row["ticker"])) or "")
    if icao:
        out["metar_station"] = icao
        fill_ts = parse_ts(row["fill_time"]).timestamp()
        times = list(((edges.weather_check.state.get("metar") or {}).get(icao) or {}).get("obs") or [])
        last = (st.get("metar_last") or {}).get(icao)
        if last:
            times.append(int(last))
        before = [x for x in times if x <= fill_ts]
        if before:
            ot = max(before)
            out["metar_obs_time"] = dt.datetime.fromtimestamp(ot, dt.timezone.utc).isoformat(timespec="minutes")
            out["metar_age_min"] = round((fill_ts - ot) / 60, 1)
    append_rows(PICKS_V2_FILE, PICKS_V2_FIELDS, [out])


def track_fills(k, st):
    """Fill quality: record what each NO pick the engine bought is worth one hour
    after it filled. If prices keep moving against us right after fills, the
    orders are being picked off by better informed traders."""
    pend = st.setdefault("fills_pending", {})
    since = int(st.get("fills_ts") or (time.time() - 86400))
    newest = since
    all_rows = []
    seen = st.setdefault("all_fills_done", [])
    for f in k.paged("/portfolio/fills", "fills", {"limit": 200, "min_ts": since}):
        t = f.get("ticker") or f.get("market_ticker") or ""
        row = fill_record(f)
        if row["trade_id"] and row["trade_id"] not in seen:     # every fill, once, for the tax records
            seen.append(row["trade_id"])
            all_rows.append(row)
        if not _is_no_buy(f):            # every NO buy is logged: the owner doesn't trade by hand,
            continue                     # and a restart can briefly forget which tickers are ours
        key = str(f.get("fill_id") or f.get("trade_id") or f"{t}:{f.get('created_time')}")
        if key in pend or key in st.get("fills_done", []):
            continue
        paid = cents(f, "no_price")
        if not paid:
            yp = cents(f, "yes_price") or cents(f, "price")
            paid = 100 - yp if yp else None
        when = f.get("created_time")
        if not paid or not when:
            continue
        pend[key] = {"t": t, "paid": paid, "when": when}
        qty = num(f, "count")
        append_rows(PICK_FILE, PICK_FIELDS, [{"fill_time": when, "ticker": t, "contracts": qty,
                                            "no_price_c": paid, "cost_usd": round(qty * paid / 100, 2)}])
        _research_log("picks_v2", lambda: log_pick_v2(st, {"fill_time": when, "ticker": t, "contracts": qty,
                                                           "no_price_c": paid,
                                                           "cost_usd": round(qty * paid / 100, 2)}))
        newest = max(newest, int(parse_ts(when).timestamp()))
    st["fills_ts"] = newest
    rows = []
    for key, p in list(pend.items()):
        age_h = (now() - parse_ts(p["when"])).total_seconds() / 3600
        if age_h > 48:
            pend.pop(key)
            continue
        if age_h < FILL_MARK_AFTER_H:
            continue
        m = k.req("GET", f"/markets/{p['t']}").get("market", {})
        yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
        if m.get("result") in ("yes", "no"):
            mark = 100 if m["result"] == "no" else 0
        elif yb is not None and ya:
            mark = 100 - (yb + ya) / 2
        else:
            continue
        rows.append({"fill_time": p["when"], "ticker": p["t"], "no_paid_c": p["paid"],
                     "mark_1h_c": round(mark, 1), "move_c": round(mark - p["paid"], 1)})
        pend.pop(key)
        done = st.setdefault("fills_done", [])
        done.append(key)
        del done[:-500]
    append_rows(FILL_FILE, FILL_FIELDS, rows)
    append_rows(ALL_FILL_FILE, ALL_FILL_FIELDS, all_rows)
    del seen[:-300]                  # only to skip re-sends between syncs; the sync dedupes by trade_id
    backfill_all_fills(k, st)        # last: today's fills and marks never wait for the backfill
    return len(rows)


def track_clv(st):
    """Closing line value for sports picks: compare the YES price we sold (by
    buying NO) with the books' fair price right before the game. Positive =
    we sold above the closing fair price, the best early sign of a real edge."""
    pend = st.get("clv_pending") or {}
    rows = []
    for t, p in list(pend.items()):
        mins = (parse_ts(p["start"]) - now()).total_seconds() / 60
        if mins < -15:
            pend.pop(t)                       # missed the window
            continue
        if mins > edges.CLV_WINDOW_MIN:
            continue
        try:
            close = edges.closing_prob(p["sport"], p["team"], p["start"], st)
        except Exception:
            close = None
        if close is None:
            continue
        rows.append({"game_start": p["start"], "ticker": t, "team": p["team"],
                     "yes_sold_c": p["yes_c"], "fair_at_pick_c": p["fair_c"],
                     "fair_close_c": round(close * 100, 2),
                     "clv_c": round(p["yes_c"] - close * 100, 2)})
        pend.pop(t)
    append_rows(CLV_FILE, CLV_FIELDS, rows)
    return len(rows)


ADD_ON_YES_C = 15        # weather pick going against us: YES bid first reaches this...
ADD_ON_FRAC = 0.02       # ...buy NO once more with 2% of equity (backtest: the cheap NO after a spike won
                         # 76% at ~75c, +8% to +12% per $1 on both halves last year, +6.5% the year before)
TAKER_FEE_RATE = 0.07
ADD_ON_MIN_NO_C = 85     # the add-on was tested on tail picks only


def add_on_spikes(k, st, positions, resting, cash, equity):
    """Once per market, when YES on one of our weather NO picks climbs to ADD_ON_YES_C or more,
    buy more NO at the current NO ask (immediate or cancel). Returns cents spent."""
    mine = set(st.get("engine_tickers", []))
    done = st.setdefault("added_on", [])
    busy = {o["ticker"] for o in resting}
    resting_cost = sum(int(num(o, "remaining_count") * (cents(o, "no_price") or 0)) for o in resting)
    exposure = sum(abs(money_c(p, "market_exposure")) for p in positions)
    room = min(cash - resting_cost - int(CASH_RESERVE * equity),
               int(MAX_AT_RISK * equity) - exposure - resting_cost)
    spent = 0
    for p in positions:
        t = p.get("ticker", "")
        if num(p, "position") >= 0 or t not in mine or t in done or t in busy \
                or not t.startswith(WEATHER_PREFIXES):
            continue
        if abs(money_c(p, "market_exposure")) < ADD_ON_MIN_NO_C * abs(num(p, "position")):
            continue                     # only cheap-tail picks (NO bought at 85c+), not middle brackets
        m = k.req("GET", f"/markets/{t}").get("market", {})
        yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
        if not yb or not ya or yb < ADD_ON_YES_C or yb >= 99:
            continue
        price = 100 - yb                                  # NO ask
        try:                     # state can be older after a restart: check the real fills too
            if any(_is_no_buy(f) and (cents(f, "no_price") or 100 - (cents(f, "yes_price") or 0))
                   <= 100 - ADD_ON_YES_C for f in k.paged("/portfolio/fills", "fills",
                                                          {"ticker": t, "limit": 100})):
                done.append(t)
                continue
        except Exception:
            continue
        count = max(1, int(ADD_ON_FRAC * equity) // price)
        body = {"ticker": t, "side": "ask", "count": f"{count}.00", "price": f"{yb / 100:.4f}",
                "time_in_force": "immediate_or_cancel",
                "self_trade_prevention_type": "taker_at_cross", "client_order_id": str(uuid.uuid4())}
        cost = order_cost_c(body, TAKER_FEE_RATE)
        if cost > room - spent or cost > equity * 0.03:
            continue
        if DRY_RUN:
            log(["would_add_no", t, price, count, f"{cost / 100:.2f}", "", f"YES at {yb}c"])
        else:
            try:
                r = submit_order(k, body, fee_rate=TAKER_FEE_RATE, kind="add_on")
                log(["add_no", t, price, count, f"{cost / 100:.2f}", "",
                     f"YES at {yb}c, filled {r.get('fill_count', '?')}"])
            except RuntimeError as e:
                log(["error", t, price, count, "", "", "add on: " + str(e)[:150]])
                continue
        done.append(t)
        del done[:-500]
        spent += cost
    return spent


def stop_loss(k):
    """Sell NO picks the engine made once YES reaches STOP_LOSS_YES_C (the lowprob
    is now the favourite). Never touches positions the engine did not open."""
    if STOP_LOSS_YES_C is None:
        return 0                          # hold every pick to settlement
    try:
        st = load_state()
    except StateUnreadable:
        return 0                          # without our tickers we can't tell our picks apart
    mine = set(st.get("engine_tickers", []))
    if not mine:
        return 0
    sold = 0
    for p in k.paged("/portfolio/positions", "market_positions", {"limit": 200}):
        pos = num(p, "position")
        t = p.get("ticker", "")
        if pos >= 0 or t not in mine:
            continue
        m = k.req("GET", f"/markets/{t}").get("market", {})
        yb, ya = cents(m, "yes_bid"), cents(m, "yes_ask")
        if not yb or yb < STOP_LOSS_YES_C or not ya:
            continue
        count = int(abs(pos))
        price = min(ya, yb + 5)           # don't chase a very wide spread
        body = {"ticker": t, "side": "bid", "count": f"{count}.00",
                "price": f"{price / 100:.4f}", "time_in_force": "immediate_or_cancel",
                "self_trade_prevention_type": "taker_at_cross", "reduce_only": True,
                "client_order_id": str(uuid.uuid4())}
        if DRY_RUN:
            log(["would_stop_loss", t, 100 - price, count, "", "", f"YES at {yb}c"])
        else:
            try:
                r = submit_order(k, body, kind="stop_loss")
                log(["stop_loss", t, 100 - price, count, "", "",
                     f"YES at {yb}c, sold {r.get('fill_count', '?')}"])
                sold += 1
            except RuntimeError as e:
                log(["error", t, 100 - price, count, "", "", "stop loss: " + str(e)[:150]])
    return sold


def record_features(k, c):
    """Save what this pick looked like when we placed it, so winners and losers can be
    compared once they settle (the backtest found no difference at entry except price;
    these are the signals it could not see: order book, who is trading, live readings)."""
    f = dict(c.get("features") or {}, time=now().isoformat(timespec="seconds"),
             ticker=c["ticker"], score=round(c["score"], 6))
    since = int(time.time() - 3600)
    yes_c = no_c = n_yes = big = 0
    for tr in k.req("GET", "/markets/trades", params={"ticker": c["ticker"], "min_ts": since,
                                                      "limit": 1000}).get("trades", []):
        q = num(tr, "count")
        if (tr.get("taker_outcome_side") or tr.get("taker_side")) == "yes":
            yes_c += q
            n_yes += 1
            big = max(big, q)
        else:
            no_c += q
    f.update(yes_taker_1h=int(yes_c), no_taker_1h=int(no_c), yes_trades_1h=n_yes, biggest_yes_1h=int(big))
    if f.get("mtype") == "weather" and c["series"].startswith("KXHIGH"):
        try:
            h = edges.high_so_far(c["series"], edges.weather_check.state)
            ys = edges.yes_values({"ticker": c["ticker"], **(c.get("market") or {})})
            if h is not None and ys:
                f["temp_margin_f"] = round(min(ys) - h, 1)      # how far today's high is below YES
        except Exception:
            pass
    append_rows(FEATURE_FILE, FEATURE_FIELDS, [f])


def make_room(k, st, resting, cand, need_c, date_risk=None):
    """Cash is short for a better pick: cancel our unfilled resting orders that rank
    lower (expected profit per dollar per day) until enough is free. Returns cents freed.
    date_risk (K2b, cents at risk per date) loses each cancelled order's cost too."""
    scores = st.get("order_score", {})
    worse = sorted((o for o in resting
                    if o.get("ticker") in scores and scores[o["ticker"]] < cand["score"] * 0.8),
                   key=lambda o: scores[o["ticker"]])
    freed = 0
    for o in worse:
        if freed >= need_c:
            break
        try:
            k.req("DELETE", f"/portfolio/events/orders/{o['order_id']}", params={"market_ticker": o["ticker"]})
        except Exception:
            continue
        cost = int(num(o, "remaining_count") * (cents(o, "no_price") or 0))
        freed += cost
        day = ticker_date(o["ticker"])
        if _scan_ctx is not None:
            _scan_ctx.release(cost, day)   # the gate sees the freed money too
        if date_risk is not None and day:
            date_risk[day] = date_risk.get(day, 0) - cost
        resting.remove(o)
        log(["cancel", o["ticker"], cents(o, "no_price"), "", "", "",
             f"made room for a better pick ({cand['ticker']})"])
    return freed


SETTLE_LOOKBACK_DAYS, SETTLE_MAX_DAYS = 14, 90


def settle_days(st):
    """How far back to ask Kalshi for settlements: 14 days, or further after a long gap
    (back to the last complete fetch plus a day, at most 90), so an outage loses nothing."""
    last = st.get("settled_through")
    if not last:
        return SETTLE_LOOKBACK_DAYS
    gap = (time.time() - float(last)) / 86400 + 1
    return int(min(SETTLE_MAX_DAYS, max(SETTLE_LOOKBACK_DAYS, gap + 0.999)))


def order_delta(o):
    """Change to our YES-signed position if this resting order fills (+ buys YES, - buys NO),
    or None when the order's direction can't be read. Old API: side yes/no + action buy/sell;
    events API: side bid (buy YES) / ask (sell YES, i.e. buy NO)."""
    q = num(o, "remaining_count") or num(o, "count") or 0
    side = str(o.get("side") or "").lower()
    action = str(o.get("action") or "").lower()
    if side in ("yes", "no") and action in ("buy", "sell"):
        sign = 1 if (side == "yes") == (action == "buy") else -1
    else:
        book = side if side in ("bid", "ask") else str(o.get("book_side") or "").lower()
        if book not in ("bid", "ask"):
            return None
        sign = 1 if book == "bid" else -1
    return sign * q


def reduces_position(o, positions):
    """True only for an order that can just shrink or close what we hold: reduce_only, or one
    whose full fill moves the position toward zero without crossing it. Unknown = False."""
    if o.get("reduce_only") is True:
        return True
    d = order_delta(o)
    if d is None or d == 0:
        return False
    held = sum(num(p, "position") for p in positions if p.get("ticker") == o.get("ticker"))
    return held != 0 and (held > 0) != (d > 0) and abs(d) <= abs(held)


def cancel_entries(k, resting, positions):
    """Paused: cancel every resting order that could open or add to a position, right away.
    Orders that only reduce a position stay. A failed cancel is logged and the order is kept
    in the list, so the next scan (every few minutes, paused) tries again."""
    keep = []
    for o in resting:
        if reduces_position(o, positions):
            keep.append(o)
            continue
        if DRY_RUN:                       # practice mode never changes the account
            log(["would_cancel", o["ticker"], cents(o, "no_price"), "", "", "", "paused: no new entries"])
            continue
        try:
            k.req("DELETE", f"/portfolio/events/orders/{o['order_id']}",
                  params={"market_ticker": o["ticker"]})
            log(["cancel", o["ticker"], cents(o, "no_price"), "", "", "", "paused: no new entries"])
        except Exception as e:
            keep.append(o)
            log(["warn", o.get("ticker", ""), cents(o, "no_price"), "", "", "",
                 f"pause cancel failed, retry next scan: {str(e)[:120]}"])
    return keep


def manage_existing(k, st, resting, cancel_old=True):
    """Everything that watches money already committed: settlements, fill and closing line
    tracking, order outcomes, stale order cancels (unless paused: then only position reducing
    orders are left and they stay). Runs every scan, paused or not; it never opens a position."""
    try:
        started = time.time()
        added = merge_settlements(SETTLE_FILE, fetch_settlements(k, settle_days(st)))
        st["settled_through"] = started    # everything settled before this is saved (state written at the scan's end)
        if added:
            print(f"Saved {added} newly settled picks.")
    except Exception as e:
        log(["warn", "", "", "", "", "", f"settlements: {str(e)[:150]}"])

    if not DRY_RUN:
        try:
            if track_clv(st):              # clv.csv rows written: save now, or a crash would repeat them
                save_state(st)
        except Exception as e:
            log(["warn", "", "", "", "", "", f"closing line: {str(e)[:150]}"])
        try:
            before = _snap(st, FILL_KEYS)
            track_fills(k, st)
            if _snap(st, FILL_KEYS) != before:     # picks.csv rows written: save now, or a crash would repeat them
                save_state(st)
        except Exception as e:
            log(["warn", "", "", "", "", "", f"fill tracking: {str(e)[:150]}"])

    if cancel_old:
        resting = cancel_stale(k, resting)
    for job in (lambda: track_orders(k, st, resting), lambda: log_metar(st)):
        try:
            job()
        except Exception as e:
            log(["warn", "", "", "", "", "", f"data log: {str(e)[:150]}"])
    return resting


def drawdown_peak(st, equity):
    """The peak the 30% drawdown pause is measured from: the all time peak, or, when
    DD_PEAK_SINCE is set, the highest equity seen since then (kept in st["dd_peak_c"])."""
    if not DD_PEAK_SINCE:
        return st["peak_equity_c"]
    if st.get("dd_peak_since") != DD_PEAK_SINCE:
        st["dd_peak_since"], st["dd_peak_c"] = DD_PEAK_SINCE, equity
    st["dd_peak_c"] = max(st.get("dd_peak_c") or 0, equity)
    return st["dd_peak_c"]


def renew_order(k, st, o):
    """Amend arm: push a resting entry's expiry ORDER_LIFETIME_MIN on. Only the expiry: no price and
    the same total count (filled + resting), which keeps its place in the queue (Kalshi amend v2).
    Never resent: an unclear answer is read back from Kalshi at the next scan. True if renewed."""
    oid = o.get("order_id")
    errs = st.setdefault("amend_errors", {})
    day = now().date().isoformat()
    if (errs.get(day, 0) >= AMEND_MAX_ERRORS_DAY or os.path.exists(PAUSE_FLAG) or SYNC_STALE
            or location_blocked()):
        return False
    total = num(o, "fill_count") + num(o, "remaining_count")
    if not oid or total <= 0:
        return False
    new_exp = int(time.time() + ORDER_LIFETIME_MIN * 60)
    body = {"ticker": o["ticker"], "side": "ask", "count": f"{total:.2f}", "expiration_time": new_exp}
    price = cents(o, "no_price")
    try:
        submit_order(k, body, kind="amend", path=f"/portfolio/events/orders/{oid}/amend")
    except OrderUncertain as e:
        log(["amend_uncertain", o["ticker"], price, "", "", "", str(e)[:150]])
        errs = {day: errs.get(day, 0) + 1}     # counts toward the daily stop: no silent 5xx loop
        st["amend_errors"] = errs
        if errs[day] >= AMEND_MAX_ERRORS_DAY:
            log(["amend_off", "", "", "", "", "", f"{errs[day]} failed amends today: no more until tomorrow"])
        return False
    except RuntimeError as e:
        msg = str(e)
        if "AMEND_ORDER_NO_OP" in msg:
            log(["amend_noop", o["ticker"], price, "", "", "", msg[:150]])
        elif "-> 404" in msg:
            log(["amend_gone", o["ticker"], price, "", "", "", msg[:150]])
        else:
            errs = {day: errs.get(day, 0) + 1}
            st["amend_errors"] = errs
            log(["amend_error", o["ticker"], price, "", "", "", msg[:150]])
            if errs[day] >= AMEND_MAX_ERRORS_DAY:
                log(["amend_off", "", "", "", "", "", f"{errs[day]} failed amends today: no more until tomorrow"])
        return False
    info = st.setdefault("orders_open", {}).get(oid)
    if info is not None:
        info["renewals"] = info.get("renewals", 0) + 1
    log(["amend", o["ticker"], price, f"{total:g}", "", "",
         "expiry -> " + dt.datetime.fromtimestamp(new_exp, dt.timezone.utc).isoformat(timespec="seconds")])
    return True


def entry_body(c, count):
    """The order for a new NO pick. V2 orders are priced in YES terms: buying NO at 90c is an
    "ask" at 10c."""
    return {"ticker": c["ticker"], "side": "ask",
            "count": f"{count}.00", "price": f"{(100 - c['price']) / 100:.4f}",
            "time_in_force": "good_till_canceled",
            "expiration_time": int(time.time() + ORDER_LIFETIME_MIN * 60),
            "self_trade_prevention_type": "taker_at_cross",
            "post_only": True, "client_order_id": str(uuid.uuid4())}


def _clears_scan_ctx(fn):
    """run_once's scan context lives only while run_once runs (cleared in a finally)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        global _scan_ctx
        try:
            return fn(*a, **kw)
        finally:
            _scan_ctx = None
    return wrapper


@_clears_scan_ctx
def run_once(k):
    """One scan. The account reading and manage_existing run every time; PAUSED.flag (or a
    new drawdown pause) only stops new entries: add ons and new picks.
    The state is written once, at the end (K18), plus at once where losing it would cost:
    a new peak or day, a day stop, fill and closing line rows, every order sent or in doubt."""
    global _scan_ctx
    _scan_ctx = None                      # a new scan never reuses the last one's context
    try:
        st = load_state(with_cache=True)
    except StateUnreadable:
        if "state_unreadable" not in _warned:     # one critical alert per process, then the
            _warned.add("state_unreadable")       # crash rows and the health check keep it loud
            log(["STATE_UNREADABLE", "", "", "", "", "", STATE_UNREADABLE_MSG])
        # Our resting entries would stay up unwatched (no guard, no stale cancel, no expiry sent):
        # pull them the same way a pause does, every scan until it works. Reducing orders stay.
        try:
            _, _, positions, resting = account_snapshot(k)
            cancel_entries(k, resting, positions)
        except Exception as e:            # a network error must not hide the alert below
            log(["warn", "", "", "", "", "", f"state unreadable: cancelling entries failed: {str(e)[:120]}"])
        raise                             # no scan, no orders; nothing saved over the bad file
    try:
        return _scan(k, st)
    finally:
        save_state(st, cache=True)


def settle_date_risk(positions, resting):
    """K2b: cents that can be lost per date (the date in the ticker): what our NO positions cost
    (market_exposure) plus the full cost of every resting order. Tickers without a date are left out."""
    out = {}
    for p in positions:
        d = ticker_date(p.get("ticker"))
        if d:
            out[d] = out.get(d, 0) + abs(money_c(p, "market_exposure"))
    for o in resting:
        d = ticker_date(o.get("ticker"))
        if d:
            out[d] = out.get(d, 0) + int(num(o, "remaining_count") * (cents(o, "no_price") or 0))
    return out


_date_cap_logged = {}     # (ticker, date) -> hour already logged, so a skipped pick logs once an hour
_limit_logged = {}        # (ticker, limit) -> hour already logged


def limit_skip(c, limit):
    """While the amend arm runs (AMEND_RENEW_PCT > 0): a candidate that passed every check but was
    dropped by a money or count limit gets one limit_skip row per hour, so the amend score can tell
    "not placed because of a limit" from "no longer a pick"."""
    if AMEND_RENEW_PCT <= 0:
        return
    hour = now().strftime("%Y-%m-%dT%H")
    key = (c["ticker"], limit)
    if _limit_logged.get(key) == hour:
        return
    _limit_logged[key] = hour
    for old in list(_limit_logged)[:-500]:
        _limit_logged.pop(old, None)
    log(["limit_skip", c["ticker"], c.get("price", ""), "", "", "", limit])


def _scan(k, st):
    global _scan_ctx
    cash, equity, positions, resting = account_snapshot(k)
    before = _snap(st, PEAK_KEYS)
    st["peak_equity_c"] = max(st.get("peak_equity_c", 0), equity)
    dd_peak = drawdown_peak(st, equity)
    if _snap(st, PEAK_KEYS) != before:
        save_state(st)
    with open(EQUITY_FILE, "a") as f:
        f.write(f"{now().isoformat(timespec='seconds')},{equity / 100:.2f},{cash / 100:.2f}\n")
    print(f"Equity ${equity / 100:.2f}  cash ${cash / 100:.2f}  "
          f"positions {len(positions)}  resting {len(resting)}")

    paused = os.path.exists(PAUSE_FLAG)
    if not paused and equity < (1 - DRAWDOWN_PAUSE) * dd_peak:
        open(PAUSE_FLAG, "w").write("paused " + now().isoformat())
        log(["PAUSE", "", "", "", "", "", f"equity {equity} below limit"])
        paused = True
    if paused:
        print("Paused: no new entries. Delete PAUSED.flag to resume. Still tracking the account.")
    elif SYNC_STALE:
        print("No sync from GitHub for too long: no new entries until one arrives (A1). Still tracking the account.")
        paused = True
    if paused:
        resting = cancel_entries(k, resting, positions)
        manage_existing(k, st, resting, cancel_old=False)   # orders left only reduce positions
        if SHADOW_LF_ON and not st.get("shadow_lf_ended"):
            # keep the late favorites shadow log running while paused: find_candidates only reads
            # (GET) and writes log rows; its candidates are dropped here and no order is ever sent
            try:
                find_candidates(k, st, edges.blocked_series(SETTLE_FILE, st.get("series_cat"))
                                | set(EXTRA_BLOCKED))
            except Exception as e:
                log(["warn", "", "", "", "", "", f"shadow scan while paused: {str(e)[:150]}"])
        return

    # daily loss limit, measured from the first reading of the day (US Eastern)
    day = now().astimezone(ET).date().isoformat()
    before = _snap(st, DAY_KEYS)
    if st.get("day") != day:
        st["day"], st["day_start_equity_c"], st["day_stopped"] = day, equity, False
    day_stop = equity <= st["day_start_equity_c"] * (1 - DAILY_LOSS_LIMIT)
    if day_stop and not st.get("day_stopped"):
        log(["DAY_STOP", "", "", "", "", "",
             f"down {1 - equity / st['day_start_equity_c']:.0%} today, no new picks until tomorrow"])
        st["day_stopped"] = True
    if _snap(st, DAY_KEYS) != before:     # a new day or a day stop: written at once
        save_state(st)

    resting = manage_existing(k, st, resting)
    if location_blocked():
        print("Location block: no new entries until LOCATION_BLOCKED.flag is deleted. Still tracking the account.")
        return
    # risk gate context: after manage_existing, so orders it cancelled are not counted
    _scan_ctx = risk.ScanContext(
        cash=cash, equity=equity, exposure=sum(abs(money_c(p, "market_exposure")) for p in positions),
        resting_cost=sum(int(num(o, "remaining_count") * (cents(o, "no_price") or 0)) for o in resting),
        dd_peak=dd_peak, day_start=st.get("day_start_equity_c") or 0,
        positions=positions, limits=risk_limits(), date_risk=settle_date_risk(positions, resting))
    global _micro_category
    _micro_category = micro_category_fn(k, st)
    micro_load(k, _scan_ctx)
    if not day_stop and not rules.WEATHER_TAILS_ONLY:   # add ons are off while only tails run
        try:
            spent = add_on_spikes(k, st, positions, resting, cash, equity)
            cash -= spent
            save_state(st)
        except Exception as e:
            log(["warn", "", "", "", "", "", f"add on: {str(e)[:150]}"])
    if day_stop:
        print("Daily loss limit reached: no new picks today.")
        return

    held_tickers = {p["ticker"] for p in positions} | {o["ticker"] for o in resting}
    held_events = set()
    series_count = {}
    city_count = {}
    region_count = {}
    no_cost = {}                          # NO price paid or offered per ticker, cents
    for p in positions:
        q = abs(num(p, "position"))
        if q:
            no_cost[p["ticker"]] = abs(money_c(p, "market_exposure")) / q
    for o in resting:
        no_cost.setdefault(o["ticker"], cents(o, "no_price") or 100)
    for t in held_tickers:
        tag = event_tag(t, 100 - no_cost.get(t, 100))
        held_events.add(t.rsplit("-", 1)[0] + tag)
        held_events.add(game_key(t) + tag)
        series_count[series_of(t)] = series_count.get(series_of(t), 0) + 1
        city = edges.city_of(series_of(t))
        if city:
            city_count[city] = city_count.get(city, 0) + 1
            rk = (edges.weather_region(series_of(t)), ticker_date(t))
            region_count[rk] = region_count.get(rk, 0) + 1

    def cat_of(ticker):
        hit = st.get("series_cat", {}).get(series_of(ticker))
        return (hit or {}).get("c", "") or "unknown"

    cat_count = {}
    for t in held_tickers:
        cat_count[cat_of(t)] = cat_count.get(cat_of(t), 0) + 1

    resting_cost = sum(int(num(o, "remaining_count") * (cents(o, "no_price") or 0))
                       for o in resting)
    exposure = sum(abs(money_c(p, "market_exposure")) for p in positions)
    spendable = min(cash - resting_cost - int(CASH_RESERVE * equity),
                    int(MAX_AT_RISK * equity) - exposure - resting_cost)
    date_risk = settle_date_risk(positions, resting)
    date_cap = int(MAX_PER_SETTLE_DATE * equity)
    type_stats = EXTRA_TYPE_STATS or edges.type_stats(SETTLE_FILE, st.get("series_cat"))

    shard_cash = shard_balances(k, cash)
    placed = 0
    errors = 0
    blocked = edges.blocked_series(SETTLE_FILE, st.get("series_cat")) | set(EXTRA_BLOCKED)
    if blocked:
        print("Skipping losing series:", ", ".join(sorted(blocked)))
    candidates = find_candidates(k, st, blocked)
    _scan_ctx.created = time.time()      # the candidate search can be slow; the account numbers are the scan's own
    unsure = st.setdefault("uncertain_orders", {})
    forbidden = st.setdefault("forbidden_orders", {})
    hold_s = (ORDER_LIFETIME_MIN + 5) * 60      # any order Kalshi may have created has expired by then
    for d, keep_s in ((unsure, hold_s), (forbidden, FORBIDDEN_SKIP_H * 3600)):
        for t in [t for t, ts in d.items() if time.time() - ts > keep_s]:
            d.pop(t, None)
    renew, amended = {}, 0
    if AMEND_RENEW_PCT > 0 and not DRY_RUN:
        mine = st.get("orders_open", {})
        for o in resting:
            exp = order_expiry(o)
            if (o.get("order_id") in mine and order_arm(o.get("ticker")) == "amend" and exp is not None
                    and (exp - now()).total_seconds() <= AMEND_RENEW_LEFT_MIN * 60):
                renew[o["ticker"]] = o
    for i, c in enumerate(candidates):
        if c["ticker"] in renew:         # amend arm: same pick at the same price -> keep its place in line
            o = renew.pop(c["ticker"])
            if cents(o, "no_price") == c["price"] and amended < AMEND_MAX_PER_RUN:
                amended += renew_order(k, st, o)
            elif amended >= AMEND_MAX_PER_RUN:
                log(["amend_cap", c["ticker"], c["price"], "", "", "", f"{AMEND_MAX_PER_RUN} amends this scan"])
            continue
        if placed >= MAX_NEW_ORDERS_PER_RUN:
            for rest in candidates[i:]:          # only those the earlier checks would have let through
                t = rest["ticker"]
                tg = event_tag(t, rest.get("yes_mid") or 0)
                if (t in renew or t in unsure or t in forbidden or t in held_tickers
                        or rest.get("event", "") + tg in held_events or rest.get("game", "") + tg in held_events):
                    continue
                limit_skip(rest, "max_new_orders")
            break
        if c["ticker"] in unsure or c["ticker"] in forbidden:
            continue                     # unclear earlier order, or Kalshi refused this market
        tag = event_tag(c["ticker"], c.get("yes_mid") or 0)
        if (c["ticker"] in held_tickers or c["event"] + tag in held_events
                or c["game"] + tag in held_events):
            continue
        if series_count.get(c["series"], 0) >= MAX_PER_SERIES:
            limit_skip(c, "series")
            continue
        city = edges.city_of(c["series"])
        if city and city_count.get(city, 0) >= MAX_PER_CITY:
            limit_skip(c, "city")
            continue                             # same weather station already carries 2 picks
        rk = (edges.weather_region(c["series"]), ticker_date(c["ticker"])) if city else None
        if rk and region_count.get(rk, 0) >= MAX_PER_WEATHER_SYSTEM:
            limit_skip(c, "region")
            continue                             # same region, same day: one weather system
        cat = cat_of(c["ticker"])
        cap = MAX_PER_WEATHER if c["series"].startswith(WEATHER_PREFIXES) else MAX_PER_CATEGORY
        if cat_count.get(cat, 0) >= cap:
            limit_skip(c, "category")
            continue                     # too much riding on one category
        raw_cat = (st.get("series_cat", {}).get(c["series"]) or {}).get("c", "")
        frac = edges.pick_fraction(rules.classify(c["series"], raw_cat), c["price"], type_stats)
        if c.get("mtype") == "weather":
            try:
                cond = edges.day_conditions(c["series"], ticker_date(c["ticker"]), edges.weather_check.state)
            except Exception:
                cond = None
            frac = min(edges.SIZE_MAX, max(edges.SIZE_MIN,
                       frac * edges.weather_size_mult(c["series"], c["ticker"], c.get("yes_mid"), cond)))
        if c.get("reason") == "weather_impossible_value":
            frac = edges.SIZE_MAX                  # the station can't report a YES value
        if rules.cheap_no(c.get("mtype"), c.get("yes_mid"), c["series"]):
            frac = edges.SIZE_MAX                  # cheap NO band and sports favorites: 3%
        c["gap"] = None
        if c.get("mtype") == "weather" and (c.get("yes_mid") or 0) >= edges.WEATHER_MID_C:
            try:
                c["gap"] = edges.model_gap(c["series"], c["ticker"], ticker_date(c["ticker"]),
                                           c.get("yes_mid"), edges.weather_check.state)
            except Exception:
                c["gap"] = None
            if c["gap"] is not None and c["gap"] >= edges.MID_BOOST_GAP:
                frac = edges.MID_BOOST_FRAC        # market far above the model: double size
        pick_budget = int(frac * equity)            # bigger where the edge is proven
        count = max(1, pick_budget // c["price"])
        cost = order_cost_c(entry_body(c, count), c.get("fee_rate"))
        day = ticker_date(c["ticker"])
        if day and date_risk.get(day, 0) + cost > date_cap:      # K2b, before make_room cancels anything
            hour = now().strftime("%Y-%m-%dT%H")
            if _date_cap_logged.get((c["ticker"], day)) != hour:
                _date_cap_logged[(c["ticker"], day)] = hour
                for key in list(_date_cap_logged)[:-500]:
                    _date_cap_logged.pop(key, None)
                log(["date_cap", c["ticker"], c["price"], count, f"{cost / 100:.2f}", "",
                     f"{day}: {date_risk.get(day, 0)}c at risk + {cost}c > {date_cap}c (7.5% of equity)"])
            continue
        if cost > spendable and not DRY_RUN:        # free cash from worse resting orders first,
            spendable += make_room(k, st, resting, c, cost - spendable, date_risk)   # then shrink to fit
        if cost > spendable:
            count = max(1, spendable // c["price"])
            cost = order_cost_c(entry_body(c, count), c.get("fee_rate"))
        if cost > max(pick_budget * 1.5, equity * 0.03) or cost > spendable:   # 1 contract ok on small balances
            limit_skip(c, "spendable" if cost > spendable else "order_ceiling")
            continue
        if shard_cash.get(c["shard"], 0) < cost:
            limit_skip(c, "shard_cash")
            continue                     # no money on that market's shard

        body = entry_body(c, count)
        if day:
            date_risk[day] = date_risk.get(day, 0) + cost    # sent or maybe sent: counts from now on
        if DRY_RUN:
            log(["would_buy_no", c["ticker"], c["price"], count, f"{cost / 100:.2f}",
                 f"{c['net']:.1%}", c["title"][:60]])
        else:
            try:
                resp = submit_order(k, body, fee_rate=c.get("fee_rate"))
                errors = 0
                if c.get("clv"):
                    st.setdefault("clv_pending", {})[c["ticker"]] = dict(
                        c["clv"], yes_c=100 - c["price"])
                oid = resp.get("order_id") or (resp.get("order") or {}).get("order_id")
                if oid:
                    st.setdefault("orders_open", {})[oid] = {
                        "ticker": c["ticker"], "price": c["price"], "count": count,
                        "placed": now().isoformat(timespec="seconds"), "arm": order_arm(c["ticker"])}
                pm = st.setdefault("placed_mid", {})
                pm[c["ticker"]] = c.get("yes_mid")     # what YES cost when we posted, for the guard
                st.setdefault("order_score", {})[c["ticker"]] = c["score"]
                for old in list(st["order_score"])[:-300]:
                    st["order_score"].pop(old, None)
                if len(pm) > 300:
                    for old in list(pm)[:-300]:
                        pm.pop(old, None)
                bt = st.setdefault("engine_tickers", [])
                if c["ticker"] not in bt:
                    bt.append(c["ticker"])
                    del bt[:-500]
                try:
                    record_features(k, c)
                except Exception:
                    pass
                try:
                    if c.get("book"):
                        append_rows(BOOK_FILE, BOOK_FIELDS, [{
                            "time": now().isoformat(timespec="seconds"), "ticker": c["ticker"],
                            "no_price_c": c["price"], "count": count,
                            "book": json.dumps(c["book"], separators=(",", ":"))[:4000]}])
                except Exception:
                    pass
                try:
                    ym = c.get("yes_mid")
                    kind = ("weather middle" if c.get("mtype") == "weather" and (ym or 0) >= edges.WEATHER_MID_C
                            else "weather tail" if c.get("mtype") == "weather"
                            else "cheap NO band" if rules.mid_no(c.get("mtype"), ym)
                            else "sports favorite" if rules.sports_fav(c.get("mtype"), ym, c["series"]) else "lowprob")
                    append_rows(PRED_FILE, PRED_FIELDS, [{
                        "time": now().isoformat(timespec="seconds"), "ticker": c["ticker"], "mtype": c.get("mtype"), "kind": kind,
                        "yes_mid": ym, "no_price_c": c["price"], "frac": round(frac, 4),
                        "model_yes_pct": round(ym - c["gap"], 1) if c.get("gap") is not None else "",
                        "gap": round(c["gap"], 1) if c.get("gap") is not None else ""}])
                except Exception:
                    pass
                log(["buy_no", c["ticker"], c["price"], count, f"{cost / 100:.2f}",
                     f"{c['net']:.1%}",
                     f"filled {resp.get('fill_count', '?')} | {c['title'][:50]}"
                     + (f" | model gap {c['gap']:.0f}" if c.get("gap") is not None else "")])
            except RuntimeError as e:
                log(["error", c["ticker"], c["price"], count, "", "", str(e)[:200]])
                if isinstance(e, ComplianceBlock):
                    break                  # location refusal: no more orders this run (or until cleared)
                if isinstance(e, OrderForbidden):
                    forbidden[c["ticker"]] = time.time()
                    save_state(st)       # a 403 is never retried, even after a crash
                    if len(forbidden) >= FORBIDDEN_ESCALATE:
                        set_location_block(f"{len(forbidden)} markets refused with 403 in {FORBIDDEN_SKIP_H}h: "
                                           + str(e)[:200])
                        break
                errors += 1
                if isinstance(e, OrderUncertain):
                    # it may exist: hold the market like a placed order (budget, limits, guard) and
                    # don't post there again until any such order has expired
                    unsure[c["ticker"]] = time.time()
                    st.setdefault("placed_mid", {})[c["ticker"]] = c.get("yes_mid")
                    bt = st.setdefault("engine_tickers", [])
                    if c["ticker"] not in bt:
                        bt.append(c["ticker"])
                        del bt[:-500]
                    save_state(st)
                    if errors >= 2:
                        break
                else:
                    if errors >= 2:        # same problem twice: stop, don't spam
                        break
                    continue
        spendable -= cost
        shard_cash[c["shard"]] = shard_cash.get(c["shard"], 0) - cost
        held_events.add(c["event"] + tag)
        held_events.add(c["game"] + tag)
        held_tickers.add(c["ticker"])
        series_count[c["series"]] = series_count.get(c["series"], 0) + 1
        if city:
            city_count[city] = city_count.get(city, 0) + 1
            region_count[rk] = region_count.get(rk, 0) + 1
        cat_count[cat] = cat_count.get(cat, 0) + 1
        placed += 1
        save_state(st)                   # the order is ours from now on (guard, stop loss), even after a crash

    _research_log("book_flags", lambda: flush_book_flags(st))   # log only (K-C3), after the orders
    if placed == 0:
        print("Nothing worth placing this run.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true", help="keep running every 30 min")
    args = ap.parse_args()
    load_config()
    load_env()
    check_live_config()
    if API_KEY_ID.startswith("PASTE"):
        sys.exit("No Kapp key ID found. Add the API key ID secret.")
    k = Kapp(API_KEY_ID, os.path.join(HERE, PRIVATE_KEY_FILE))
    print("DRY RUN, no real orders." if DRY_RUN else "LIVE MODE.")
    while True:
        try:
            run_once(k)
        except Exception as e:
            log(["crash", "", "", "", "", "", str(e)[:200]])
        if not args.loop:
            break
        time.sleep(LOOP_MINUTES * 60)


if __name__ == "__main__":
    main()
