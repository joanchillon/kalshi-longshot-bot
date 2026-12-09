"""K-MICRO: the 50 USD test budget for the scarce ideas lane (Joan, Dec 9 2026: "separa 50 usd para pruebas si").

An internal budget inside the Kalshi account (no money moves between accounts). Orders of kind "micro" pass every
general limit of the K7 gate (risk.py) plus the micro rules in risk.micro_reasons():
* "used" at most 50 USD in total and 15 USD per idea (Dec 9 2026, the Coordinator's option A under Joan's "decide
  tu"): the taker cost of open and uncertain micro orders, plus the cost of micro positions not yet settled, plus the
  net loss of the settled ones (winnings offset losses, never below zero: they never fund new risk). Never refilled:
  once 50 USD are lost, another batch needs another yes from Joan. An order that ended without a full fill frees its
  unfilled part only after it was reconciled with Kalshi; until then its full taker cost counts. Settlements are read
  from Kalshi (/portfolio/settlements), never assumed from the ledger; sale proceeds are ignored (worst case).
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
only shrink a micro position (they never give budget back); "settle" once Kalshi lists the ticker's settlement, with
the payout of the contracts micro orders still held (capped by the account's own settled count). An intent with no closing line counts in full.
Pure parts (no network); engine.py does the IO and the Kalshi reconciliation.
"""
import json
import os
import re
import time

MICRO_ENABLED = False          # turning it on is a live change: Joan's approval, PR and restart
TOTAL_CAP_C = 5000             # 50 USD used (open + unsettled + net loss settled), never refilled
IDEA_CAP_C = 1500              # 15 USD used per idea, same count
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


_COID_RE = re.compile(r"^mic-(?P<idea>[A-Za-z0-9_]+)-(?P<hex>[0-9a-f]{32})$")


def coid(idea, uuid_hex):
    """mic-<idea>-<uuid4 hex>; anything else is refused (the gate and idea_of read the idea the same way)."""
    c = f"{COID_PREFIX}{idea}-{uuid_hex}"
    if not _COID_RE.match(c):
        raise ValueError(f"bad micro client_order_id {c!r}: idea [A-Za-z0-9_]+, suffix 32 lowercase hex")
    return c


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
    """(used cents in total, {coid: open intent}); see usage()."""
    u = usage(lines)
    return u["total"], u["open"]


def usage(lines):
    """What the ledger says is used: {"total": cents, "ideas": {idea: cents}, "open": {coid: open intent},
    "groups": {(idea, ticker): position}}. Per order: its intent cost (taker) while open; nothing once 'rejected'
    (never reached Kalshi); once 'final' (reconciled with Kalshi) its filled cost moves to its (idea, ticker)
    position. A position counts its full cost until a 'settle' line (from Kalshi's settlement), then its net loss
    (cost - payout, may be negative). used = open + unsettled cost + max(0, settled net), per idea and in total."""
    orders, groups = {}, {}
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
            o = orders[c]
            o.update(committed_c=0, closed=True)
            g = groups.setdefault((o["idea"], o["ticker"]), {"spent_c": 0, "held": 0, "t": o["t"], "payout_c": None})
            g["spent_c"] += min(o["cost_c"], max(0, int(ln["filled_c"])))
            g["held"] += o["dir"] * max(0, int(ln.get("filled") or 0))
        elif ev == "reduce":
            g = groups.setdefault((ln.get("idea", ""), ln.get("ticker", "")),
                                  {"spent_c": 0, "held": 0, "t": ln.get("t", 0), "payout_c": None})
            g["held"] += int(ln.get("delta") or 0)
        elif ev == "settle":
            g = groups.get((ln.get("idea", ""), ln.get("ticker", "")))
            if g is not None and g["payout_c"] is None:
                g["payout_c"] = max(0, int(ln.get("payout_c") or 0))
    return _used(((o["idea"], o["committed_c"]) for o in orders.values() if not o["closed"]),
                 ((k[0], g["spent_c"], g["payout_c"]) for k, g in groups.items()),
                 **{"open": {c: o for c, o in orders.items() if not o["closed"]}, "groups": groups})


def _used(open_costs, positions, **extra):
    """used = open + unsettled cost + max(0, settled net), per idea and in total. open_costs: (idea, cents);
    positions: (idea, spent cents, payout cents or None while unsettled)."""
    per = {}
    for idea, c in open_costs:
        per.setdefault(idea, [0, 0])[0] += c
    for idea, spent, payout in positions:
        p = per.setdefault(idea, [0, 0])
        if payout is None:
            p[0] += spent
        else:
            p[1] += spent - payout
    total = sum(a for a, _ in per.values()) + max(0, sum(b for _, b in per.values()))
    return dict({"total": total, "ideas": {i: a + max(0, b) for i, (a, b) in per.items()}}, **extra)


def idea_of(c):
    """The idea id in a well formed client_order_id (see coid()), else "" (the gate never sends such an order)."""
    m = _COID_RE.match(c) if isinstance(c, str) else None
    return m.group("idea") if m else ""


def payout_c(held, result, account_counts):
    """Cents paid at settlement for `held` YES-signed micro contracts, never more than the account's own settled
    count on the winning side (account_counts: {"yes": n, "no": n}, shared by the caller across ideas). Any result
    other than yes or no pays nothing (worst case)."""
    if result not in ("yes", "no") or held == 0 or (held > 0) != (result == "yes"):
        return 0
    n = min(abs(held), max(0, int(account_counts.get(result, 0))))
    account_counts[result] = account_counts.get(result, 0) - n
    return 100 * n


def held(lines):
    """{ticker: YES-signed contracts the micro budget holds}, from usage()'s positions (the same count the payout
    uses): filled micro buys with the direction of their intent, minus every "reduce" order in full (fail closed:
    fewer reduces pass)."""
    out = {}
    for (_, t), g in usage(lines)["groups"].items():
        out[t] = out.get(t, 0) + g["held"]
    return out


def kalshi_used(orders, settlements, fee):
    """The same "used" from Kalshi's own record alone (an upper bound: limit prices, taker fee, sale proceeds
    ignored, payouts capped by the account's settled counts). orders: normalized dicts {coid, status, filled,
    remaining, price_c, ticker, delta} (engine.micro_orders_from_kalshi; delta: YES-signed contracts per filled
    contract, 0 if unreadable); settlements: {ticker: {"result", "yes", "no"}}; fee(count, price_c) in cents.
    Returns {"total": cents, "ideas": {idea: cents}}."""
    open_costs, groups = [], {}
    for o in orders:
        if not is_micro_coid(o.get("coid")):
            continue
        idea, p, filled = idea_of(o["coid"]), o["price_c"], o["filled"]
        if o["status"] not in TERMINAL:                    # resting or any non-terminal: may still fill
            open_costs.append((idea, o["remaining"] * p + fee(o["remaining"], p)))
        g = groups.setdefault((idea, o.get("ticker", "")), [0, 0])
        g[0] += filled * p + fee(filled, p)
        g[1] += int(o.get("delta") or 0) * filled
    counts = {t: {"yes": s.get("yes", 0), "no": s.get("no", 0)} for t, s in settlements.items()}
    positions = []
    for (idea, t), (spent, held) in sorted(groups.items()):
        s = settlements.get(t)
        positions.append((idea, spent, None if s is None else payout_c(held, s.get("result"), counts[t])))
    return _used(open_costs, positions)


def append(path, row):
    """One ledger line, flushed to disk before returning. Any failure raises (the caller blocks the order)."""
    row = dict(row)
    row.setdefault("t", round(time.time(), 3))
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())
