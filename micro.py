"""K-MICRO: the 50 USD test budget for the scarce ideas lane (Joan, Dec 9 2026: "separa 50 usd para pruebas si").

An internal budget inside the Kalshi account (no money moves between accounts). Orders of kind "micro" pass every
general limit of the K7 gate (risk.py) plus the micro rules in risk.micro_reasons():
* a cumulative cap of 50 USD committed: fills (never given back, not even when they settle) plus resting and
  uncertain micro orders. An order that ended without a full fill frees its unfilled part only after it was
  reconciled with Kalshi; until then its full taker cost counts.
* at most 2 USD per bet, counted with the taker fee (worst case) even for maker orders;
* only series listed by an enabled idea, never sports (category or ticker prefix; unknown category blocks);
* MICRO_ENABLED, MICRO_PAUSED.flag and a readable ledger with its genesis line. A missing ledger blocks too
  (deleting it must never open another 50 USD); the first one is created by hand at install.
Micro rules always block, even when risk.ENFORCE is False. An order that only reduces a micro position (its
contracts filled by earlier micro orders on that ticker, per the ledger) passes before the micro rules (closing is
always allowed, as in K7), even with MICRO_ENABLED off; it never gives budget back. A micro order that would only
reduce a position the micro budget did not open gets every micro rule.

The ledger (micro_ledger.jsonl in ENGINE_DATA_DIR, append only) gets an "intent" line BEFORE the order is sent, then
"sent", "uncertain" or "rejected" (a definite refusal); "final" once Kalshi gives a terminal status (canceled or executed),
or, for an order never confirmed "sent", after an hour with no trace of it in Kalshi (a "sent" one stays open at
full cost until Kalshi closes it); "reduce" for orders that
only shrink a micro position (they never give budget back). An intent with no closing line counts in full.
Pure parts (no network); engine.py does the IO and the Kalshi reconciliation.
"""
import json
import os
import time

MICRO_ENABLED = False          # turning it on is a live change: Joan's approval, PR and restart
TOTAL_CAP_C = 5000             # 50 USD committed, cumulative, never refilled
PER_BET_CAP_C = 200            # 2 USD per bet, taker fee included
COID_PREFIX = "mic-"
LEDGER_NAME = "micro_ledger.jsonl"
PAUSE_NAME = "MICRO_PAUSED.flag"
MICRO_EPOCH = 1796774400       # 2026-12-09T00:00Z, before any mic- order: Kalshi's floor is read from here, not
                               # from the ledger's genesis (a rewritten genesis must never hide older orders)
TERMINAL = ("canceled", "executed")   # the only Kalshi statuses that close a micro order; any other stays open

# Ideas allowed to send micro orders. Each one comes in its own PR with its accepted pre-registration and Joan's
# quote. Shape: "id": {"series": {"KXSERIES", ...}, "registro": "LOG.md row + sha256", "enabled": True}
IDEAS = {}

# second barrier after the category check: ticker prefixes of sports series (never allowed)
SPORTS_PREFIXES = ("KXNFL", "KXNBA", "KXMLB", "KXNHL", "KXNCAA", "KXMLS", "KXEPL", "KXUFC", "KXPGA", "KXATP",
                   "KXWTA", "KXF1", "KXNASCAR", "KXWNBA", "KXSOCCER", "KXTENNIS", "KXGOLF", "KXBOX", "KXCRICKET",
                   "KXMMA", "KXSB", "KXMVE", "KXUCL", "KXLALIGA", "KXSERIEA", "KXBUND", "KXLIGUE")


class LedgerError(RuntimeError):
    """The ledger is missing, unreadable or has no genesis line: micro orders are blocked."""


def coid(idea, uuid_hex):
    return f"{COID_PREFIX}{idea}-{uuid_hex}"


def is_micro_coid(c):
    return isinstance(c, str) and c.startswith(COID_PREFIX)


def is_sports(ticker, category):
    return str(category or "").strip().lower() == "sports" or str(ticker or "").upper().startswith(SPORTS_PREFIXES)


def read_ledger(path):
    """Parsed lines. Raises LedgerError if the file is missing, has a bad line or does not start with genesis."""
    if not os.path.exists(path):
        raise LedgerError("micro ledger missing")
    lines = []
    try:
        with open(path, encoding="utf-8") as f:
            for n, raw in enumerate(f, 1):
                if raw.strip():
                    lines.append(json.loads(raw))
    except (OSError, ValueError) as e:
        raise LedgerError(f"micro ledger unreadable: {type(e).__name__}") from e
    if not lines or lines[0].get("ev") != "genesis":
        raise LedgerError("micro ledger has no genesis line")
    return lines


def summarize(lines):
    """(committed cents, {coid: open intent}) from the ledger. Committed per order: its intent cost (taker) until
    a 'rejected' (never reached Kalshi: 0) or a 'final' (reconciled with Kalshi: the filled cost, never more than
    the intent)."""
    orders = {}
    for ln in lines:
        c, ev = ln.get("coid"), ln.get("ev")
        if ev == "intent":
            orders[c] = {"cost_c": int(ln["cost_c"]), "committed_c": int(ln["cost_c"]), "closed": False,
                         "t": ln.get("t", 0), "ticker": ln.get("ticker", ""), "price_c": ln.get("price_c"),
                         "idea": ln.get("idea", ""), "dir": int(ln.get("dir") or 0), "sent": False}
        elif c in orders and ev == "sent":
            orders[c]["sent"] = True
        elif c in orders and ev == "rejected":
            orders[c].update(committed_c=0, closed=True)
        elif c in orders and ev == "final":
            orders[c].update(committed_c=min(orders[c]["cost_c"], max(0, int(ln["filled_c"]))), closed=True)
    committed = sum(o["committed_c"] for o in orders.values())
    return committed, {c: o for c, o in orders.items() if not o["closed"]}


def held(lines):
    """{ticker: YES-signed contracts the micro budget holds}: filled micro buys (from their "final" lines, with the
    direction of their intent) minus every "reduce" order in full (fail closed: fewer reduces pass)."""
    dirs, out = {}, {}
    for ln in lines:
        ev, t = ln.get("ev"), ln.get("ticker", "")
        if ev == "intent":
            dirs[ln.get("coid")] = (t, int(ln.get("dir") or 0))
        elif ev == "final" and ln.get("coid") in dirs:
            t, sign = dirs[ln["coid"]]
            out[t] = out.get(t, 0) + sign * max(0, int(ln.get("filled") or 0))
        elif ev == "reduce":
            out[t] = out.get(t, 0) + int(ln.get("delta") or 0)
    return out


def kalshi_committed_c(orders, fee):
    """What Kalshi's own record of our micro orders commits: fills plus what may still fill (any non-terminal
    status), taker fee.
    orders: normalized dicts {coid, status, filled, remaining, price_c} (engine.micro_orders_from_kalshi);
    fee(count, price_c) in cents."""
    total = 0
    for o in orders:
        if not is_micro_coid(o.get("coid")):
            continue
        p, filled = o["price_c"], o["filled"]
        rest = o["remaining"] if o["status"] not in TERMINAL else 0   # resting or any non-terminal: may still fill
        total += filled * p + fee(filled, p) + rest * p + fee(rest, p)
    return total


def append(path, row):
    """One ledger line, flushed to disk before returning. Any failure raises (the caller blocks the order)."""
    row = dict(row)
    row.setdefault("t", round(time.time(), 3))
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())
