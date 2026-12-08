"""AUD-2 K1: an unreadable state.json stops new orders (fail closed, R4) and a restart restores it from
the repo copy; the drawdown peak since DD_PEAK_SINCE survives a lost state (R3); equity reads
portfolio_value_dollars first and never falls back to cost in silence."""
import csv, json, os, sys, tempfile
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())       # tests never write to the repo
os.environ.setdefault("RUN_TOKEN", "test-only"); os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:9")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server, engine as kb, remote_run  # noqa: E402

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def log_actions():
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE) as f:
        return [r["action"] for r in csv.DictReader(f)]


def corrupt():
    with open(kb.STATE_FILE, "w") as f:
        f.write('{"peak_equity_c": 190')               # cut half way, like a full disk


class NoCalls:
    """A client that fails the test if the engine talks to Kalshi."""
    def req(self, *a, **k):
        raise AssertionError("the engine called Kalshi with an unreadable state")

    def paged(self, *a, **k):
        raise AssertionError("the engine called Kalshi with an unreadable state")


class Book:
    """An account with one resting entry (buy NO on E) and one order that only reduces a position
    (sell NO on R, which we hold): records every request."""
    def __init__(self):
        self.calls = []

    def req(self, method, path, **kw):
        self.calls.append((method, path))
        if path == "/portfolio/balance":
            return {"balance_dollars": "100.00", "portfolio_value_dollars": "5.00"}
        return {}

    def paged(self, path, key, params):
        if "positions" in path:
            return iter([{"ticker": "R", "position": -5, "market_exposure": 480}])
        return iter([{"order_id": "e1", "ticker": "E", "action": "buy", "side": "no",
                      "remaining_count": 3, "no_price": 96},
                     {"order_id": "r1", "ticker": "R", "action": "sell", "side": "no",
                      "remaining_count": 2, "no_price": 97, "reduce_only": True}])


# ---- R4: load_state fails closed
if os.path.exists(kb.STATE_FILE):
    os.remove(kb.STATE_FILE)
ok(kb.load_state() == {"peak_equity_c": 0}, "no file yet: empty state as before")
kb.save_state({"peak_equity_c": 19000, "engine_tickers": ["A"]})
ok(kb.load_state()["engine_tickers"] == ["A"])
for bad in ('{"peak_equity_c": 190', "[1, 2]", ""):
    with open(kb.STATE_FILE, "w") as f:
        f.write(bad)
    try:
        kb.load_state()
        ok(False, f"read {bad!r} as a state")
    except kb.StateUnreadable:
        ok(True)

# the scan: no scan and no new order, our resting entries pulled (reducing orders stay), one
# critical row, the bad file left as it was
corrupt()
kb.DRY_RUN = False
book = Book()
for _ in range(2):
    try:
        kb.run_once(book)
        ok(False, "scan ran on an unreadable state")
    except kb.StateUnreadable:
        ok(True)
ok(not [c for c in book.calls if c[0] == "POST"], book.calls)
deletes = [c for c in book.calls if c[0] == "DELETE"]
ok(deletes == [("DELETE", "/portfolio/events/orders/e1")] * 2, deletes)
try:                                                     # a network error still raises the alert
    kb.run_once(NoCalls())
    ok(False, "scan ran on an unreadable state")
except kb.StateUnreadable:
    ok(True)
ok(any(r.startswith("state unreadable: cancelling entries failed") for r in
       [row["note"] for row in csv.DictReader(open(kb.LOG_FILE))]), "the failed cancel is logged")
ok(log_actions().count("STATE_UNREADABLE") == 1, log_actions())
ok(open(kb.STATE_FILE).read() == '{"peak_equity_c": 190', "the scan wrote over the bad file")
ok(kb.guard(NoCalls()) == 0, "the guard must not fail or trade")
ok("STATE_UNREADABLE" in remote_run.CRITICAL_ACTIONS and "STATE_UNREADABLE" in remote_run.ALERT_ACTIONS)

# the sync: keeps working, hands back the repo's copy, never saves an empty state
repo_state = {"peak_equity_c": 28749, "dd_peak_c": 19600, "engine_tickers": ["A", "B"]}
server.STATUS["state_restored"] = True
out = server.sync({"state": repo_state, "engine_tickers": ["C"],
                   "equity_marks": {"peak_equity_c": 30000}})
ok(out["state"] == repo_state, out["state"])
ok(out["error"] == kb.STATE_UNREADABLE_MSG, out["error"])
ok(any(",STATE_UNREADABLE," in r for r in out["log_rows"]), out["log_rows"])
ok(open(kb.STATE_FILE).read() == '{"peak_equity_c": 190', "the sync wrote over the bad file")

# ---- a restart (first sync after it) moves the bad file aside and restores the repo copy
server.STATUS["state_restored"] = False
out = server.sync({"state": repo_state, "engine_tickers": ["C"]})
st = kb.load_state()
ok(st["peak_equity_c"] == 28749 and st["engine_tickers"] == ["A", "B", "C"], st)
ok(out["state"]["engine_tickers"] == ["A", "B", "C"], out["state"])
moved = [n for n in os.listdir(os.path.dirname(kb.STATE_FILE)) if n.startswith("state.json.unreadable-")]
ok(len(moved) == 1, os.listdir(os.path.dirname(kb.STATE_FILE)))

# ---- R3: the drawdown peak since DD_PEAK_SINCE comes back from the equity history
since = kb.DD_PEAK_SINCE
ok(since, "DD_PEAK_SINCE is set in production")
d = tempfile.mkdtemp()
rows = [("2026-12-01T10:00:00+00:00", "287.49"),       # all time peak, before DD_PEAK_SINCE
        ("2026-12-05T20:00:00+00:00", "196.00"),
        ("2026-12-06T12:00:00+00:00", "201.37"),       # drawdown peak since DD_PEAK_SINCE
        ("2026-12-07T09:00:00", "999.00"),             # no time zone: skipped
        ("2026-12-08T03:00:00+00:00", "190.18")]
with open(os.path.join(d, "equity.csv"), "w") as f:
    f.write("\n".join(f"{t},{e},100.00" for t, e in rows) + "\n")
old_data, remote_run.DATA = remote_run.DATA, d
try:
    marks = remote_run.equity_marks()
finally:
    remote_run.DATA = old_data
ok(marks["peak_equity_c"] == 28749, marks)
ok(marks["suffix_peaks"] == [["2026-12-01T10:00:00+00:00", 28749], ["2026-12-06T12:00:00+00:00", 20137],
                             ["2026-12-08T03:00:00+00:00", 19018]], marks["suffix_peaks"])

lost = {}                                                # state lost on both sides
server.apply_equity_marks(lost, marks)
ok(lost["dd_peak_c"] == 20137 and lost["dd_peak_since"] == since, lost)
ok(kb.drawdown_peak(lost, 19018) == 20137, "the pause must be measured from 201.37, not 190.18")
kept = {"dd_peak_since": since, "dd_peak_c": 20500}     # a higher peak the history missed stays
server.apply_equity_marks(kept, marks)
ok(kept["dd_peak_c"] == 20500, kept)
moved_since = {"dd_peak_since": "2026-11-01T00:00:00+00:00", "dd_peak_c": 28749}
server.apply_equity_marks(moved_since, marks)            # an old setting: measured from the new time
ok(moved_since["dd_peak_c"] == 20137 and moved_since["dd_peak_since"] == since, moved_since)
nothing = {"dd_peak_c": 5}
server.apply_equity_marks(nothing, {"peak_equity_c": 100})   # old remote_run without suffix_peaks
ok(nothing == {"dd_peak_c": 5, "peak_equity_c": 100}, nothing)

# ---- equity: portfolio_value_dollars first, never at cost in silence
ok(kb.portfolio_value_c({"portfolio_value_dollars": "76.19", "portfolio_value": 1}) == 7619)
ok(kb.portfolio_value_c({"portfolio_value": 7619}) == 7619)
ok(kb.portfolio_value_c({"portfolio_value_dollars": "", "portfolio_value": 7619}) == 7619)
ok(kb.portfolio_value_c({"balance": 100}) is None)


class Bal:
    def __init__(self, bal): self.bal = bal

    def req(self, m, path, **kw):
        return self.bal

    def paged(self, path, key, params):
        if "positions" in path:
            return iter([{"ticker": "T", "position": 5, "market_exposure": 480}])
        return iter([])


cash, equity, pos, rest = kb.account_snapshot(Bal({"balance_dollars": "113.99", "balance": 1,
                                                   "portfolio_value_dollars": "76.19"}))
ok((cash, equity) == (11399, 19018), (cash, equity))
before = log_actions().count("warn")
cash, equity, _, _ = kb.account_snapshot(Bal({"balance": 11399}))
ok(equity == 11399 + 480, equity)
cash, equity, _, _ = kb.account_snapshot(Bal({"balance": 11399}))
ok(log_actions().count("warn") == before + 1, "at cost: one warning row, not silent, not every scan")

before = log_actions().count("warn")
cash, equity, _, _ = kb.account_snapshot(Bal({"portfolio_value_dollars": "5.00"}))
ok(cash == 0 and equity == 500 and log_actions().count("warn") == before + 1, "cash unreadable: one warning")

print(f"All {checks} K1 state checks passed.")
