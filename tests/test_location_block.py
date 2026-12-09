import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Location refusals: Kalshi answers HTTP 403 on a new order when trading isn't allowed where we are
(docs: no fixed code, don't retry). The engine must not retry, must alert, must block new orders until
a person deletes LOCATION_BLOCKED.flag, and must keep monitoring, settlements, cancels and reduce only
orders working. A 503 on a new order (location check could not finish) is reported and not resent.
Run:  python tests/test_location_block.py"""
import csv, datetime as dt, json, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402

_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
kb.risk.ENFORCE = False   # calls order paths outside a scan to test something else; the gate itself: test_risk*.py
from lease_for_tests import grant; grant(kb)  # noqa: E402

kb.DRY_RUN = False
kb.time.sleep = lambda s: None               # retries of other errors run instantly here
results = []
WA = ('{"error":{"code":"Trading_is_not_currently_allowed_in_Washington_on_markets_in_Sports,_Elections,'
      '_Politics,_Culture,_Tech_and_Science,_and_Mentions.","message":"Trading is not currently allowed"}}')
FILES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "LOCATION_FLAG", "SETTLE_FILE", "FILL_FILE",
         "FEATURE_FILE", "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE",
         "PRED_FILE", "BOOK_FILE", "QUEUE_FILE")


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


def fresh():
    d = tempfile.mkdtemp()
    for name in FILES:
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d
    kb.ALERT_OUTBOX = ""
    kb.save_state({"peak_equity_c": 10000, "series_cat": {}})
    return d


def log_text():
    return open(kb.LOG_FILE).read() if os.path.exists(kb.LOG_FILE) else ""


class Resp:
    def __init__(self, code, text="{}"):
        self.status_code, self.text = code, text

    def json(self):
        return json.loads(self.text)


class Session:
    """Stands in for requests.Session: answers from a script, records every call."""
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def request(self, method, url, params=None, data=None, headers=None, timeout=None):
        self.calls.append((method, url.split("/trade-api/v2")[-1]))
        return self.answer(method, url, data)


def client(answer):
    k = object.__new__(kb.Kapp)
    k.key_id, k.s = "test", Session(answer)
    k._headers = lambda m, p: {}
    return k


ORDER = {"ticker": "KXHIGHNY-26DEC07-T50", "side": "ask", "count": "5.00", "price": "0.0300", "post_only": True}

# 1. a 403 on a new order: not retried, flag written, logged, alert row, ComplianceBlock raised
fresh()
k = client(lambda m, u, d: Resp(403, WA) if m == "POST" else Resp(200))
try:
    kb.submit_order(k, ORDER)
    raised = None
except Exception as e:
    raised = e
check("403 on order create raises ComplianceBlock", isinstance(raised, kb.ComplianceBlock), repr(raised))
check("ComplianceBlock is still a RuntimeError (old callers keep logging it)", isinstance(raised, RuntimeError))
check("403 is sent once, never retried", sum(1 for m, _ in k.s.calls if m == "POST") == 1, k.s.calls)
check("flag file written with Kalshi's reason", os.path.exists(kb.LOCATION_FLAG)
      and "Trading_is_not_currently_allowed" in open(kb.LOCATION_FLAG).read())
check("one LOCATION_BLOCK log row (alerted at the sync)", log_text().count(",LOCATION_BLOCK,") == 1)

# 2. while blocked: new orders refused before reaching Kalshi; cancels, reads and reduce only still go
calls_before = len(k.s.calls)
try:
    kb.submit_order(k, ORDER)
    second = None
except Exception as e:
    second = e
check("blocked: next new order refused without an API call",
      isinstance(second, kb.ComplianceBlock) and len(k.s.calls) == calls_before)
check("blocked: no second LOCATION_BLOCK row", log_text().count(",LOCATION_BLOCK,") == 1)
ok = client(lambda m, u, d: Resp(200, '{"ok": true}'))
ok.req("DELETE", "/portfolio/events/orders/abc", params={"market_ticker": "T"})
ok.req("GET", "/portfolio/balance")
ok.req("GET", "/portfolio/orders/queue_positions")
check("blocked: cancels and reads still reach Kalshi", [m for m, _ in ok.s.calls] == ["DELETE", "GET", "GET"])
kb.submit_order(ok, dict(ORDER, side="bid", reduce_only=True))
check("blocked: reduce only orders still allowed (Kalshi exempts them)", ok.s.calls[-1][0] == "POST")

# 3. a 403 on a reduce only order or on a read does not set the block
fresh()
k = client(lambda m, u, d: Resp(403, '{"error":{"code":"forbidden"}}'))
for args in (("POST", "/portfolio/events/orders", None, dict(ORDER, reduce_only=True)), ("GET", "/markets/X", None, None)):
    try:
        k.req(*args)
    except RuntimeError:
        pass
check("403 on reduce only or a read: no location block", not os.path.exists(kb.LOCATION_FLAG))

# 4. 503 on a new order: uncertain, reported, never resent, no block; 503 on a read is still retried as before
fresh()
k = client(lambda m, u, d: Resp(503, '{"error":{"code":"service_unavailable"}}'))
try:
    kb.submit_order(k, ORDER)
    e503 = None
except Exception as e:
    e503 = e
check("503 on order create: sent once", sum(1 for m, _ in k.s.calls if m == "POST") == 1, k.s.calls)
check("503 on order create: OrderUncertain, not a block",
      isinstance(e503, kb.OrderUncertain) and not os.path.exists(kb.LOCATION_FLAG))
check("503 on order create: ORDER_UNCERTAIN logged", ",ORDER_UNCERTAIN,KXHIGHNY-26DEC07-T50," in log_text())
k.s.calls.clear()
try:
    k.req("GET", "/portfolio/balance")
except RuntimeError:
    pass
check("503 on a read: still retried 4 times (unchanged)", len(k.s.calls) == 4, k.s.calls)
for code in (500, 502, 504, 408):
    k = client(lambda m, u, d, c=code: Resp(c, "{}"))
    try:
        kb.submit_order(k, ORDER)
        got = None
    except Exception as e:
        got = e
    check(f"{code} on order create: uncertain, sent once", isinstance(got, kb.OrderUncertain) and len(k.s.calls) == 1)


def timeout_answer(m, u, d):
    raise _rq.Timeout("read timed out")


k = client(timeout_answer)
try:
    kb.submit_order(k, ORDER)
    got = None
except Exception as e:
    got = e
check("timeout on order create: uncertain, sent once", isinstance(got, kb.OrderUncertain) and len(k.s.calls) == 1)
try:
    k.req("GET", "/portfolio/balance")
    got = None
except Exception as e:
    got = e
check("timeout on a read: raised as before (not uncertain)", isinstance(got, _rq.Timeout))
n = [0]


def busy_then_ok(m, u, d):
    n[0] += 1
    return Resp(429, "{}") if n[0] == 1 else Resp(200, '{"order_id": "x"}')


k = client(busy_then_ok)
check("429 on order create: retried as before (Kalshi did not take it)", kb.submit_order(k, ORDER) == {"order_id": "x"}
      and len(k.s.calls) == 2)

# 4b. which 403s are location refusals
C = kb.classify_403
check("classify: Washington refusal is location", C(WA) == "location")
check("classify: sentence style code is location",
      C('{"error":{"code":"Trading_is_paused_for_your_area","message":"x"}}') == "location")
check("classify: location word in message is location",
      C('{"error":{"code":"forbidden","message":"Not available in your region"}}') == "location")
check("classify: unreadable body fails closed to location", C("<html>Access denied</html>") == "location")
check("classify: empty code fails closed to location", C('{"error":{"message":"denied"}}') == "location")
check("classify: plain lower case code is other", C('{"error":{"code":"insufficient_permissions","message":"API key cannot trade"}}') == "other")
check("classify: plain forbidden is other", C('{"error":{"code":"forbidden","message":"forbidden"}}') == "other")
fresh()
k = client(lambda m, u, d: Resp(403, '{"error":{"code":"insufficient_permissions","message":"no"}}'))
try:
    kb.submit_order(k, ORDER)
    got = None
except Exception as e:
    got = e
check("other 403: OrderForbidden, sent once, no block, logged",
      isinstance(got, kb.OrderForbidden) and not isinstance(got, kb.ComplianceBlock) and len(k.s.calls) == 1
      and not os.path.exists(kb.LOCATION_FLAG) and ",ORDER_FORBIDDEN," in log_text())

# 5. other order errors are unchanged: a 400 post only cross is a normal error, no block
fresh()
k = client(lambda m, u, d: Resp(400, '{"error":{"code":"invalid_order","details":"post only cross"}}'))
try:
    kb.submit_order(k, ORDER)
except kb.ComplianceBlock:
    check("400 is not a location block", False)
except RuntimeError:
    check("400 is not a location block", not os.path.exists(kb.LOCATION_FLAG))

# 6. outbox: when KAPP_ALERT_OUTBOX is set, the alert file is written at once
fresh()
box = tempfile.mkdtemp()
kb.ALERT_OUTBOX = box
k = client(lambda m, u, d: Resp(403, WA))
try:
    kb.submit_order(k, ORDER)
except kb.ComplianceBlock:
    pass
files = os.listdir(box)
check("outbox alert written right away", len(files) == 1 and "location" in open(os.path.join(box, files[0])).read())
kb.ALERT_OUTBOX = "/nonexistent/dir"
fresh()
try:
    kb.submit_order(client(lambda m, u, d: Resp(403, WA)), ORDER)
except kb.ComplianceBlock:
    pass
check("unwritable outbox: block still set, no crash", os.path.exists(kb.LOCATION_FLAG))


# 7. run_once while blocked: monitoring and settlements continue, stale cancels still run, no orders sent
def iso(h_ago):
    return (kb.now() - dt.timedelta(hours=h_ago)).isoformat().replace("+00:00", "Z")


class Exchange:
    def __init__(self, on_post=None):
        self.orders = {"stale": {"order_id": "stale", "ticker": "KXHIGHNY-1", "remaining_count": 5,
                                 "no_price": 97, "created_time": iso(2), "status": "resting", "side": "ask"},
                       "young": {"order_id": "young", "ticker": "KXHIGHNY-2", "remaining_count": 5,
                                 "no_price": 97, "created_time": iso(0.1), "status": "resting", "side": "ask"}}
        self.calls, self.on_post = [], on_post

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method in ("POST", "PUT"):
            if self.on_post:
                return self.on_post(body)
            raise AssertionError(f"order sent while blocked: {body}")
        if method == "DELETE":
            self.orders.pop(path.split("/")[-1], None)
            return {}
        if path == "/portfolio/balance":
            return {"balance": 9000, "portfolio_value": 10000}
        if path.startswith("/portfolio/orders/"):
            return {"order": {"status": "resting", "fill_count": 0}}
        return {"market": {}, "trades": []}

    def paged(self, path, key, params):
        self.calls.append(("GET", path))
        if path == "/portfolio/orders":
            return iter([dict(o) for o in self.orders.values()])
        if path == "/portfolio/settlements":
            return iter([{"ticker": "KXDONE-1", "settled_time": iso(1), "market_result": "no", "no_count": 3,
                          "yes_count": 0, "revenue": 300, "no_total_cost": 291, "yes_total_cost": 0, "fee_cost": 0}])
        return iter([])


fresh()
open(kb.LOCATION_FLAG, "w").write("test block")
scanned = []
real_find = kb.find_candidates
kb.find_candidates = lambda *a, **kw: scanned.append(1) or []
ex = Exchange()
kb.run_once(ex)
check("blocked run: no order sent", not any(m in ("POST", "PUT") for m, _ in ex.calls))
check("blocked run: no market scan for new picks", not scanned)
check("blocked run: equity still recorded", len(open(kb.EQUITY_FILE).read().splitlines()) == 1)
check("blocked run: settlements still recorded",
      [r["ticker"] for r in csv.DictReader(open(kb.SETTLE_FILE))] == ["KXDONE-1"])
check("blocked run: stale order still cancelled", "stale" not in ex.orders)
check("blocked run: fresh resting order left alone", "young" in ex.orders)
check("blocked run: flag kept until a person deletes it", os.path.exists(kb.LOCATION_FLAG))

# 8. a 403 during a run's order loop: stops placing at once (not after 2 errors), later runs place nothing
fresh()


def cand(t):
    return {"ticker": t, "event": t, "game": t, "series": t.split("-")[0], "price": 97, "net": 0.03,
            "fee_rate": 0.0, "clv": None, "days": 1, "score": 1.0, "title": t, "features": {}, "market": {},
            "mtype": "financial", "ends": kb.now() + dt.timedelta(hours=10), "reason": "ok", "yes_mid": 3,
            "book": None, "shard": 0}


kb.find_candidates = lambda *a, **kw: [cand("KXAAA-1"), cand("KXBBB-1"), cand("KXCCC-1")]
posts = []


def refuse(body):
    posts.append(body["ticker"])
    kb.set_location_block("POST /portfolio/events/orders -> 403: " + WA)
    raise kb.ComplianceBlock("403")


ex = Exchange(on_post=refuse)
ex.orders.clear()
kb.run_once(ex)
check("403 in the order loop: only one order attempted", posts == ["KXAAA-1"], posts)
check("403 in the order loop: block set", os.path.exists(kb.LOCATION_FLAG))
kb.run_once(ex)
check("next run: still no new order attempts", posts == ["KXAAA-1"], posts)

# 8b. an uncertain order: never resent, the market is held, other markets continue, freed after expiry
fresh()
posts = []


def first_uncertain(body):
    posts.append(body["ticker"])
    if body["ticker"] == "KXAAA-1":
        kb.log(["ORDER_UNCERTAIN", body["ticker"], "", "", "", "", "-> 503"])
        raise kb.OrderUncertain("503")
    return {"order_id": "o" + body["ticker"]}


ex = Exchange(on_post=first_uncertain)
ex.orders.clear()
kb.run_once(ex)
check("uncertain: other markets still ordered in the same run", posts == ["KXAAA-1", "KXBBB-1", "KXCCC-1"], posts)
st = kb.load_state()
check("uncertain: market recorded as held, guard can watch it",
      "KXAAA-1" in st.get("uncertain_orders", {}) and "KXAAA-1" in st.get("placed_mid", {}))
posts.clear()
kb.run_once(ex)
check("uncertain: not ordered again on the next run", "KXAAA-1" not in posts, posts)
st = kb.load_state()
st["uncertain_orders"]["KXAAA-1"] -= (kb.ORDER_LIFETIME_MIN + 6) * 60
kb.save_state(st)
posts.clear()
kb.run_once(ex)
check("uncertain: allowed again once any such order has expired", "KXAAA-1" in posts, posts)

# 8c. a non location 403: that market skipped for a day; 3 such markets in a day block new orders
fresh()
posts = []


def refuse_other(body):
    posts.append(body["ticker"])
    raise kb.OrderForbidden("403 insufficient_permissions")


ex = Exchange(on_post=refuse_other)
ex.orders.clear()
kb.run_once(ex)
check("other 403: no block after the first refusals", not os.path.exists(kb.LOCATION_FLAG))
check("other 403: stops after 2 errors as before", posts == ["KXAAA-1", "KXBBB-1"], posts)
kb.run_once(ex)
check("other 403: refused markets skipped, third market tried", posts == ["KXAAA-1", "KXBBB-1", "KXCCC-1"], posts)
check("other 403: three markets in a day block new orders", os.path.exists(kb.LOCATION_FLAG)
      and "markets refused with 403" in open(kb.LOCATION_FLAG).read())

# 9. without a block the order loop is unchanged (control)
fresh()
sent = []
ex = Exchange(on_post=lambda body: sent.append(body["ticker"]) or {"order_id": "x" + body["ticker"]})
ex.orders.clear()
kb.run_once(ex)
check("no block: all candidates still ordered", sent == ["KXAAA-1", "KXBBB-1", "KXCCC-1"], sent)
kb.find_candidates = real_find

# 10. the hand over: server reports the block, the repo keeps it, deleting it in the repo clears it
import server  # noqa: E402
d = fresh()
server.STATUS["state_restored"] = True
server.STATUS["location_reported"] = False
server.kb.LOCATION_FLAG = kb.LOCATION_FLAG
open(kb.LOCATION_FLAG, "w").write("blocked")
a = server.sync({"location_blocked": False})          # repo doesn't know yet: must not clear it
check("sync: a new block is reported, not cleared", a["location_blocked"] and os.path.exists(kb.LOCATION_FLAG))
b = server.sync({"location_blocked": True})           # repo now holds the flag
check("sync: block kept while the repo has the flag", b["location_blocked"] and os.path.exists(kb.LOCATION_FLAG))
c = server.sync({"location_blocked": False})          # Joan deleted data/LOCATION_BLOCKED.flag
check("sync: deleting the flag in the repo clears the block", not c["location_blocked"]
      and not os.path.exists(kb.LOCATION_FLAG))
e = server.sync({"location_blocked": True})           # restored from the repo after a restart
check("sync: a block in the repo is applied to the engine", e["location_blocked"] and os.path.exists(kb.LOCATION_FLAG))

# 11. alerts and health
import importlib  # noqa: E402
os.environ["RUN_TOKEN"] = "t"
os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:1")
rr = importlib.import_module("remote_run")
alert = os.path.join(tempfile.mkdtemp(), "alert.md")
rr.ALERT_FILE = alert
rr.write_alerts(["2026-12-06T07:00:00,LOCATION_BLOCK,,,,,,POST -> 403",
                 "2026-12-06T07:00:01,ORDER_UNCERTAIN,KXA-1,,,,,-> 503"])
check("sync alert names the location block", os.path.exists(alert) and "NEW ORDERS BLOCKED" in open(alert).read())
check("sync alert names the uncertain order", "no clear answer" in open(alert).read())
import health  # noqa: E402
issues = health.check({"location_blocked": True, "status": {}}, {})
check("health check reports the block (repeats every 12 h)", "location_block" in issues)
check("health check quiet without a block", "location_block" not in health.check({"status": {}}, {}))

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
