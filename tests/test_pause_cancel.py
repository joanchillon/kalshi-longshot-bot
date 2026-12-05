import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""When paused (manual flag or a drawdown pause found on this run) the engine cancels every resting
order that could open or add to a position, on that same run, keeps orders that only reduce a
position, logs failed cancels and retries them on the next run, and keeps monitoring.
Run:  python tests/test_pause_cancel.py"""
import csv, datetime as dt, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402

_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
kb.DD_PEAK_SINCE = ""; kb.rules.WEATHER_TAILS_ONLY = False  # these tests cover the normal rules (all time peak, every type)
from lease_for_tests import grant; grant(kb)  # noqa: E402

FILES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "FILL_FILE", "FEATURE_FILE",
         "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE")
kb.DRY_RUN = False
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


def fresh(peak=28749):
    d = tempfile.mkdtemp()
    for name in FILES:
        setattr(kb, name, os.path.join(d, name.lower() + ".csv"))
    kb.DATA_DIR = d
    kb.save_state({"peak_equity_c": peak, "series_cat": {}})


def iso(h_ago):
    return (kb.now() - dt.timedelta(hours=h_ago)).isoformat().replace("+00:00", "Z")


def order(oid, ticker, **kw):
    o = {"order_id": oid, "ticker": ticker, "remaining_count": 5, "no_price": 40,
         "created_time": iso(0.2), "status": "resting"}   # fresh: not stale
    o.update(kw)
    return o


class Exchange:
    def __init__(self, fail=()):
        self.cash, self.value = 9000, 10000
        self.pos = {"KXHELDNO-1": -10, "KXHELDYES-1": 4}            # YES signed, like Kalshi
        self.orders = {}
        self.fail = set(fail)                                      # order ids whose cancel errors
        self.calls, self.settlements = [], [{
            "ticker": "KXDONE-1", "settled_time": iso(1), "market_result": "yes", "no_count": 3,
            "yes_count": 0, "revenue": 0, "no_total_cost": 117, "yes_total_cost": 0, "fee_cost": 0}]

    def add(self, o):
        self.orders[o["order_id"]] = o

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method in ("POST", "PUT"):
            raise AssertionError(f"order sent while paused: {body}")
        if method == "DELETE":
            oid = path.split("/")[-1]
            if oid in self.fail:
                raise RuntimeError("503 exchange busy")
            self.orders.pop(oid, None)
            return {}
        if path == "/portfolio/balance":
            return {"balance": self.cash, "portfolio_value": self.value}
        if path.startswith("/portfolio/orders/"):
            return {"order": {"status": "resting", "fill_count": 0}}
        return {"market": {}, "trades": []}

    def paged(self, path, key, params):
        self.calls.append(("GET", path))
        if path == "/portfolio/positions":
            return iter([{"ticker": t, "position_fp": f"{q:.2f}", "market_exposure_dollars": "1.00"}
                         for t, q in self.pos.items()])
        if path == "/portfolio/orders":
            return iter([dict(o) for o in self.orders.values()])
        if path == "/portfolio/settlements":
            return iter(list(self.settlements))
        return iter([])


def log_text():
    return open(kb.LOG_FILE).read() if os.path.exists(kb.LOG_FILE) else ""


def standard_book(ex):
    ex.add(order("buy_no_old", "KXNEW-1", side="no", action="buy"))                 # entry, old API
    ex.add(order("ask_new", "KXNEW-2", side="ask"))                                  # entry, events API (buys NO)
    ex.add(order("buy_no_more", "KXHELDNO-1", side="no", action="buy"))              # adds to a NO position
    ex.add(order("close_no", "KXHELDNO-1", side="yes", action="buy", remaining_count=10))   # closes the NO
    ex.add(order("close_no_ro", "KXHELDNO-1", side="bid", reduce_only=True))         # reduce_only
    ex.add(order("sell_no_flat", "KXNEW-3", side="no", action="sell"))               # sell with nothing held: opens YES
    ex.add(order("flip", "KXHELDYES-1", side="no", action="buy", remaining_count=9))  # 4 YES held, 9 NO: crosses zero
    ex.add(order("sell_yes", "KXHELDYES-1", side="yes", action="sell", remaining_count=4))  # closes the YES
    ex.add(order("mystery", "KXNEW-4"))                                              # no side: can't tell, cancel


ENTRY_IDS = {"buy_no_old", "ask_new", "buy_no_more", "sell_no_flat", "flip", "mystery"}
REDUCE_IDS = {"close_no", "close_no_ro", "sell_yes"}

# 1. manual pause (PAUSED.flag present at the start of the run)
fresh()
ex = Exchange()
standard_book(ex)
open(kb.PAUSE_FLAG, "w").write("paused from phone")
kb.run_once(ex)
check("manual pause: every entry order cancelled on the same run", not (ENTRY_IDS & set(ex.orders)),
      ENTRY_IDS & set(ex.orders))
check("manual pause: position reducing orders kept", REDUCE_IDS == set(ex.orders), set(ex.orders))
check("manual pause: no order sent", not any(m in ("POST", "PUT") for m, _ in ex.calls))
check("manual pause: each cancel logged", log_text().count("paused: no new entries") == len(ENTRY_IDS))
check("manual pause: equity still recorded", len(open(kb.EQUITY_FILE).read().splitlines()) == 1)
check("manual pause: settlements still recorded",
      [r["ticker"] for r in csv.DictReader(open(kb.SETTLE_FILE))] == ["KXDONE-1"])
check("manual pause: flag kept", os.path.exists(kb.PAUSE_FLAG))

# 2. drawdown pause found on this run: cancels on the same run
fresh(peak=30000)                              # equity 190 < 70% of 300
ex = Exchange()
standard_book(ex)
kb.run_once(ex)
check("drawdown run writes the flag and logs PAUSE once",
      os.path.exists(kb.PAUSE_FLAG) and log_text().count("PAUSE,") == 1)
check("drawdown run cancels entry orders immediately", not (ENTRY_IDS & set(ex.orders)), set(ex.orders))
check("drawdown run keeps reducing orders", REDUCE_IDS == set(ex.orders))
check("drawdown run still saves settlements", os.path.exists(kb.SETTLE_FILE))

# 3. fresh entry orders are cancelled even though they are not stale
fresh()
ex = Exchange()
ex.add(order("young", "KXNEW-9", side="no", action="buy", created_time=iso(0.01)))
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
check("an order placed a minute ago is cancelled", "young" not in ex.orders)

# 4. old reducing orders are not cancelled as stale while paused
fresh()
ex = Exchange()
ex.add(order("old_close", "KXHELDNO-1", side="yes", action="buy", remaining_count=10, created_time=iso(48)))
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
check("a stale position reducing order is kept while paused", "old_close" in ex.orders)

# 5. cancellation failure: logged, kept, retried on the next run
fresh()
ex = Exchange(fail={"buy_no_old"})
standard_book(ex)
open(kb.PAUSE_FLAG, "w").write("paused")
kb.run_once(ex)
check("failed cancel leaves that order resting", "buy_no_old" in ex.orders)
check("failed cancel is logged as a warning", "pause cancel failed, retry next scan: 503 exchange busy" in log_text())
check("other entry orders still cancelled despite one failure", not ((ENTRY_IDS - {"buy_no_old"}) & set(ex.orders)))
check("monitoring continues after a failed cancel", len(open(kb.EQUITY_FILE).read().splitlines()) == 1)
deletes_before = sum(1 for m, p in ex.calls if m == "DELETE" and p.endswith("/buy_no_old"))
ex.fail.clear()                                 # exchange recovers
kb.run_once(ex)
deletes_after = sum(1 for m, p in ex.calls if m == "DELETE" and p.endswith("/buy_no_old"))
check("next run retries the failed cancel and succeeds", "buy_no_old" not in ex.orders and deletes_after == deletes_before + 1)
check("reducing orders still kept after the retry run", REDUCE_IDS == set(ex.orders))
check("equity recorded on both runs", len(open(kb.EQUITY_FILE).read().splitlines()) == 2)

# 6. a cancel that keeps failing is retried every run and logged every time
fresh()
ex = Exchange(fail={"ask_new"})
ex.add(order("ask_new", "KXNEW-2", side="ask"))
open(kb.PAUSE_FLAG, "w").write("paused")
for _ in range(3):
    kb.run_once(ex)
check("persistent failure retried each run", sum(1 for m, p in ex.calls if m == "DELETE") == 3)
check("persistent failure logged each run", log_text().count("pause cancel failed") == 3)

# 7. classifier unit checks
P = [{"ticker": "T", "position_fp": "-10.00"}]
check("buy NO on a NO position is an entry", not kb.reduces_position({"ticker": "T", "side": "no", "action": "buy", "remaining_count": 1}, P))
check("buy YES up to the NO held reduces", kb.reduces_position({"ticker": "T", "side": "yes", "action": "buy", "remaining_count": 10}, P))
check("buy YES beyond the NO held is an entry", not kb.reduces_position({"ticker": "T", "side": "yes", "action": "buy", "remaining_count": 11}, P))
check("events API bid on a NO position reduces", kb.reduces_position({"ticker": "T", "side": "bid", "remaining_count_fp": "3.00"}, P))
check("events API ask (buys NO) is an entry", not kb.reduces_position({"ticker": "T", "side": "ask", "remaining_count": 3}, P))
check("reduce_only always kept", kb.reduces_position({"ticker": "X", "side": "ask", "reduce_only": True}, []))
check("unknown direction treated as entry", not kb.reduces_position({"ticker": "T", "remaining_count": 1}, P))

# 8. the unpaused path is unchanged: fresh entry orders are not touched by the pause logic
fresh(peak=10000)
ex = Exchange()
ex.cash, ex.value = 20000, 10000
ex.add(order("live_entry", "KXNEW-1", side="no", action="buy"))
st = kb.load_state()
st.update(day=kb.now().astimezone(kb.ET).date().isoformat(), day_start_equity_c=40000)   # day stop: no new picks
kb.save_state(st)
kb.run_once(ex)
check("not paused: a fresh entry order is left resting", "live_entry" in ex.orders and not os.path.exists(kb.PAUSE_FLAG))

# 8b. practice mode: paused cancels are only logged, nothing is sent to the exchange
fresh()
ex = Exchange()
standard_book(ex)
open(kb.PAUSE_FLAG, "w").write("paused")
kb.DRY_RUN = True
kb.run_once(ex)
kb.DRY_RUN = False
check("practice mode sends no cancel", not any(m == "DELETE" for m, _ in ex.calls) and len(ex.orders) == 9)
check("practice mode logs would_cancel for each entry order", log_text().count("would_cancel") == len(ENTRY_IDS))

# 9. server: a pause arriving from GitHub makes the next loop pass scan at once
import server  # noqa: E402
for name in ("LOG_FILE", "EQUITY_FILE", "SETTLE_FILE", "PAUSE_FLAG", "STATE_FILE"):
    setattr(server.kb, name, getattr(kb, name))
os.path.exists(kb.PAUSE_FLAG) and os.remove(kb.PAUSE_FLAG)
server.snapshot = lambda state: {}
server.STATUS.update(state_restored=True, pause_reported=False, last_scan=12345.0)
server.sync({"paused": True, "dry_run": False})
check("new pause from GitHub schedules an immediate scan", server.STATUS["last_scan"] == 0.0)
server.STATUS["last_scan"] = 999.0
server.sync({"paused": True, "dry_run": False})
check("an already reported pause does not force extra scans", server.STATUS["last_scan"] == 999.0)

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
