import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""K-MICRO (50 USD test budget): micro rules always block (even with ENFORCE off), the ledger gets its intent
line before the POST, a missing ledger blocks, an open intent counts in full, an order that ended without a full
fill frees its unfilled part only after reconciling with Kalshi, the cap is cumulative and never refilled,
2 USD per bet with the taker fee, series must be in the idea, no sports, general limits still apply.
Run:  python tests/test_micro.py"""
import csv, json, os, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402
_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402

M, R = kb.micro, kb.risk
assert M.MICRO_ENABLED is False and M.IDEAS == {}, "the PR ships with micro off and no ideas"
kb.DRY_RUN = False
d = _tf.mkdtemp()
kb.LOG_FILE = os.path.join(d, "log.csv")
kb.MICRO_LEDGER = os.path.join(d, "micro_ledger.jsonl")
kb.MICRO_PAUSE_FLAG = os.path.join(d, "MICRO_PAUSED.flag")
kb._micro_kalshi_floor = None


class K:
    """Fake exchange: records POSTs; GET /portfolio/orders returns self.orders."""
    def __init__(self):
        self.sent, self.orders, self.fail, self.queries, self.settlements = [], [], None, [], []

    def req(self, method, path, params=None, body=None):
        if method == "POST":
            if self.fail:
                raise self.fail
            self.sent.append(body)
            return {"order": {"order_id": f"o{len(self.sent)}"}}
        return {}

    def paged(self, path, key, params):
        self.queries.append(dict(params, path=path))
        return iter(self.settlements if path == "/portfolio/settlements" else self.orders)


def rows(action):
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE, newline="") as f:
        return [r for r in csv.reader(f) if len(r) > 1 and r[1] == action]


def ledger():
    return [json.loads(x) for x in open(kb.MICRO_LEDGER, encoding="utf-8") if x.strip()]


n_id = [0]


def body(ticker="KXRAINX-26DEC10-T1", count=2, yes_price="0.40"):
    """Buys NO at 60c: 2 contracts = 120c + taker fee."""
    n_id[0] += 1
    return {"ticker": ticker, "side": "ask", "count": f"{count:.2f}", "price": yes_price, "post_only": True,
            "client_order_id": M.coid("rain1", f"{n_id[0]:032x}")}


def new_ctx(k):
    kb._scan_ctx = R.ScanContext(cash=100_000, equity=100_000, exposure=0, resting_cost=0, dd_peak=100_000,
                                 day_start=100_000, positions=[], limits=kb.risk_limits())
    kb.micro_load(k, kb._scan_ctx)
    return kb._scan_ctx


def send(k, b, idea="rain1"):
    try:
        kb.submit_order(k, b, kind="micro", idea=idea)
        return None
    except Exception as e:
        return e


kb._micro_category = lambda ser: "Climate and Weather"
k = K()

# 1. as shipped (MICRO_ENABLED off, no ideas): blocked, nothing sent, nothing read from Kalshi
ctx = new_ctx(k)
assert ctx.micro_base is None and "MICRO_ENABLED" in ctx.micro_error
e = send(k, body())
assert isinstance(e, R.RiskBlocked) and k.sent == [] and len(rows("micro_block")) == 1
print("PASS shipped off: micro blocked, nothing sent")

# turn on for the rest of the tests (test only)
M.MICRO_ENABLED = True
M.IDEAS["rain1"] = {"series": {"KXRAINX"}, "registro": "test", "enabled": True}

# 2. no ledger: blocked (deleting it must never open another 50 USD)
ctx = new_ctx(k)
assert ctx.micro_base is None and "missing" in ctx.micro_error
assert isinstance(send(k, body()), R.RiskBlocked) and k.sent == []
print("PASS no ledger: blocked")

# 3. ledger without genesis, and a corrupt ledger: blocked
open(kb.MICRO_LEDGER, "w").write('{"ev": "intent", "coid": "x", "cost_c": 1}\n')
assert new_ctx(k).micro_base is None
open(kb.MICRO_LEDGER, "w").write('{"ev": "genesis"}\nnot json\n')
assert new_ctx(k).micro_base is None
print("PASS ledger without genesis or corrupt: blocked")

# genesis written by hand at install
open(kb.MICRO_LEDGER, "w").write(json.dumps({"ev": "genesis", "t": time.time() - 3600}) + "\n")

# 4. with ENFORCE off, a micro breaking a rule still does not go out
R.ENFORCE = False
ctx = new_ctx(k)
assert ctx.micro_base == 0, ctx.micro_error
assert isinstance(send(k, body(count=5)), R.RiskBlocked) and k.sent == []    # 5 x 60c > 2 USD
R.ENFORCE = True
print("PASS ENFORCE off: micro still blocked")

# 5. per bet cap with the taker fee: 3 NO at 60c = 180c + taker fee 6c = 186c ok; 200c + fee above
assert send(k, body(count=3)) is None and len(k.sent) == 1
cost = R.order_cost_c(body(count=3), kb.TAKER_FEE_RATE)
assert cost == 180 + R.fee_cents(3, 60, kb.TAKER_FEE_RATE) <= 200
b2 = body(count=3, yes_price="0.34")      # 3 NO at 66c = 198c: 200c or less maker, above 200c with the taker fee
assert R.order_cost_c(b2, kb.MAKER_FEE_RATE) <= 200
assert R.order_cost_c(b2, kb.TAKER_FEE_RATE) > 200 and isinstance(send(k, b2), R.RiskBlocked)
print("PASS per bet cap counted with the taker fee")

# 6. ledger order: intent before the POST, then sent
L = ledger()
assert [x["ev"] for x in L[1:3]] == ["intent", "sent"] and L[1]["cost_c"] == cost and L[1]["idea"] == "rain1"
assert len(rows("micro_order")) == 1
print("PASS intent line before the POST, then sent")

# 7. series not in the idea, sports by category, sports by prefix, unknown category, bad client_order_id
assert isinstance(send(k, body(ticker="KXHIGHNY-26DEC10-T50")), R.RiskBlocked)
M.IDEAS["rain1"]["series"] |= {"KXNFLGAME", "KXSNOWX"}
assert isinstance(send(k, body(ticker="KXNFLGAME-26DEC10-T1")), R.RiskBlocked)         # prefix
kb._micro_category = lambda ser: "Sports"
assert isinstance(send(k, body(ticker="KXSNOWX-26DEC10-T1")), R.RiskBlocked)           # category
kb._micro_category = lambda ser: ""
assert isinstance(send(k, body(ticker="KXSNOWX-26DEC10-T1")), R.RiskBlocked)           # unknown
kb._micro_category = lambda ser: "Climate and Weather"
bad = body(); bad["client_order_id"] = "plain-uuid"
assert isinstance(send(k, bad), R.RiskBlocked)
assert isinstance(send(k, body(), idea="other"), R.RiskBlocked)                        # idea not enabled
assert len(k.sent) == 1
print("PASS series outside the idea, sports, unknown category, bad id, unknown idea: blocked")

# 8. MICRO_PAUSED.flag blocks; a general limit (orders per scan) blocks a micro too
open(kb.MICRO_PAUSE_FLAG, "w").close()
assert isinstance(send(k, body()), R.RiskBlocked)
os.remove(kb.MICRO_PAUSE_FLAG)
kb._scan_ctx.new_orders = kb.MAX_NEW_ORDERS_PER_RUN
assert isinstance(send(k, body()), R.RiskBlocked)
assert len(k.sent) == 1
print("PASS MICRO_PAUSED.flag and the general limits apply")

# 9. two micros in one scan that together pass the cap: the second is blocked
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "intent", "coid": "mic-rain1-old", "cost_c": 4700,
                                             "t": time.time()}) + "\n")
k.orders = [{"client_order_id": "mic-rain1-old", "status": "resting", "fill_count": 0, "remaining_count": 1,
             "no_price": 60}]
ctx = new_ctx(k)                         # 186 (sent above) + 4700 (open) = 4886
assert ctx.micro_base == 4886, ctx.micro_base
assert send(k, body(count=1)) is None    # 60 + taker fee 2 = 62 -> 4948
assert isinstance(send(k, body(count=1)), R.RiskBlocked)                               # 4948 + 62 > 5000
assert len(k.sent) == 2
print("PASS two micros in one scan: the second over the cap is blocked")

# 10. an intent with no closing line counts in full (engine died between the POST and the ledger)
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "intent", "coid": "mic-rain1-lost", "cost_c": 30,
                                             "t": time.time()}) + "\n")
committed, open_ = M.summarize(M.read_ledger(kb.MICRO_LEDGER))
assert "mic-rain1-lost" in open_ and committed == 4886 + 62 + 30
print("PASS an intent with no close counts in full")

# 11. an order that ended without a full fill frees its unfilled part only after reconciling with Kalshi
k.orders = [{"client_order_id": "mic-rain1-old", "status": "resting", "fill_count": 0, "remaining_count": 1,
             "no_price": 60}]
assert new_ctx(k).micro_base == 4978      # still resting: counts in full
k.orders = [{"client_order_id": "mic-rain1-old", "status": "canceled", "fill_count": 10, "remaining_count": 0,
             "no_price": 60}]
ctx = new_ctx(k)                          # 10 filled at 60c + taker fee: 600 + 17 = 617 instead of 4700
fill = 600 + R.fee_cents(10, 60, kb.TAKER_FEE_RATE)
assert ctx.micro_base == 4978 - 4700 + fill, ctx.micro_base
assert any(x["ev"] == "final" and x["coid"] == "mic-rain1-old" for x in ledger())
k.orders = []                             # Kalshi forgets the order: the final line stays, nothing comes back
assert new_ctx(k).micro_base == 4978 - 4700 + fill
print("PASS unfilled part freed only after reconciling with Kalshi")

# 12. Kalshi's record counts when it is larger than the ledger (read once per process)
kb._micro_kalshi_floor = None
k.orders = [{"client_order_id": "mic-rain1-x", "status": "executed", "fill_count": 80, "remaining_count": 0,
             "side": "no", "action": "buy", "no_price": 60, "yes_price": 40}]
assert new_ctx(k).micro_base == 80 * 60 + R.fee_cents(80, 60, kb.TAKER_FEE_RATE)
kb._micro_kalshi_floor = None
# the floor uses the order's own side: a YES buy at 5c counts 5c, not the 95c of the other side; a sale counts 0
k.orders = [{"client_order_id": "mic-rain1-y", "status": "executed", "fill_count": 20, "remaining_count": 0,
             "side": "yes", "action": "buy", "yes_price": 5, "no_price": 95},
            {"client_order_id": "mic-rain1-z", "status": "executed", "fill_count": 20, "remaining_count": 0,
             "side": "yes", "action": "sell", "yes_price": 5, "no_price": 95}]
seen = kb.micro_orders_from_kalshi(k, 0)
assert [o["price_c"] for o in seen] == [5, 0], seen
assert M.kalshi_used(seen, {}, lambda n, p: kb.fee_cents(n, p, kb.TAKER_FEE_RATE))["total"] == 100 + R.fee_cents(20, 5, kb.TAKER_FEE_RATE)
k.orders = [{"client_order_id": "mic-rain1-w", "status": "executed", "fill_count": 1, "remaining_count": 0,
             "yes_price": 5, "no_price": 95}]
assert kb.micro_orders_from_kalshi(k, 0)[0]["price_c"] == 95       # side unreadable: the larger (fail safe)
kb._micro_kalshi_floor = None
k.orders = []
new_ctx(k)
print("PASS the larger of ledger and Kalshi counts")

# 13. uncertain answer: counted, ledger says uncertain; a 403 refusal: rejected (frees it)
k.fail = kb.OrderUncertain("timeout")
assert isinstance(send(k, body(count=1)), kb.OrderUncertain)
k.fail = kb.OrderForbidden("403")
assert isinstance(send(k, body(count=1)), kb.OrderForbidden)
k.fail = None
evs = [x["ev"] for x in ledger()[-4:]]
assert evs == ["intent", "uncertain", "intent", "rejected"], evs
k.fail = kb.OrderRejected("POST -> 400: invalid_parameters")       # what req raises on a definite 4xx
assert isinstance(send(k, body(count=1)), kb.OrderRejected)
k.fail = None
assert [x["ev"] for x in ledger()[-2:]] == ["intent", "rejected"]
print("PASS uncertain counts, a 403 or a definite 4xx is rejected")

# a definite 4xx from the exchange becomes OrderRejected; 409 and 429 do not (409 may be an existing duplicate)
class _R:
    def __init__(self, code):
        self.status_code, self.text = code, '{"error": {"code": "x"}}'
    def json(self):
        return {}
for code, want in ((400, kb.OrderRejected), (422, kb.OrderRejected), (409, RuntimeError)):
    api = kb.Kapp.__new__(kb.Kapp)
    api.s = type("S", (), {"request": lambda self, *a, **kw: _R(code)})()
    api._headers = lambda method, path: {}
    try:
        api.req("POST", "/portfolio/events/orders", body={"ticker": "X"})
        got = None
    except Exception as e:
        got = e
    assert type(got) is want, (code, repr(got))
print("PASS 400/422 raise OrderRejected, 409 stays a plain error")

# an open intent with no trace in Kalshi after an hour never existed: closed with nothing filled
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "intent", "coid": "mic-rain1-ghost", "cost_c": 150,
                                             "t": time.time() - 2 * 3600}) + "\n")
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "intent", "coid": "mic-rain1-young", "cost_c": 150,
                                             "t": time.time() - 600}) + "\n")
k.orders = []
before, _ = M.summarize(M.read_ledger(kb.MICRO_LEDGER))
new_ctx(k)
after, open_ = M.summarize(M.read_ledger(kb.MICRO_LEDGER))
assert after == before - 150 and "mic-rain1-ghost" not in open_ and "mic-rain1-young" in open_
print("PASS an old intent with no trace in Kalshi is closed; a recent one keeps counting")

# ultra 1. the real category lookup (no monkeypatch): Kalshi answers {"series": {...}}; the shared weekly cache
# st["series_cat"] gets the category and fee type the main strategy reads (maker fee and category checks)
class KS:
    def req(self, method, path, params=None, body=None):
        assert method == "GET" and path == "/series/KXRAINX", path
        return {"series": {"category": "Climate and Weather", "fee_type": "quadratic_with_maker_fees",
                           "fee_multiplier": 1}}
st = {}
assert kb.micro_category_fn(KS(), st)("KXRAINX") == "Climate and Weather"
assert st["series_cat"]["KXRAINX"]["c"] == "Climate and Weather"
assert st["series_cat"]["KXRAINX"]["f"] == "quadratic_with_maker_fees", st
import inspect  # noqa: E402
assert "_micro_category = micro_category_fn(k, st)" in inspect.getsource(kb._scan)
print("PASS category lookup unwraps the series object; the shared cache keeps category and fee type")

# ultra 2. a "sent" order with no trace in Kalshi after two hours stays open at full cost
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "intent", "coid": "mic-rain1-sent", "cost_c": 120,
                                             "t": time.time() - 2 * 3600}) + chr(10))
open(kb.MICRO_LEDGER, "a").write(json.dumps({"ev": "sent", "coid": "mic-rain1-sent", "order_id": "x"}) + chr(10))
k.orders = []
before, _ = M.summarize(M.read_ledger(kb.MICRO_LEDGER))
new_ctx(k)
after, open_ = M.summarize(M.read_ledger(kb.MICRO_LEDGER))
assert after == before and "mic-rain1-sent" in open_
print("PASS a sent order missing from Kalshi stays open at full cost")

# ultra 3. only canceled or executed close an order; any other status keeps it open (and Kalshi's floor counts it)
k.orders = [{"client_order_id": "mic-rain1-sent", "status": "pending", "fill_count": 1, "remaining_count": 1,
             "side": "no", "action": "buy", "no_price": 60}]
new_ctx(k)
assert "mic-rain1-sent" in M.summarize(M.read_ledger(kb.MICRO_LEDGER))[1]
fee = lambda n, p: kb.fee_cents(n, p, kb.TAKER_FEE_RATE)
assert M.kalshi_used([{"coid": "mic-a-11111111111111111111111111111111", "status": "pending", "filled": 1, "remaining": 1, "price_c": 60}], {},
                    fee)["total"] == 120 + 2 * fee(1, 60)
k.orders[0].update(status="executed", fill_count=2, remaining_count=0)
new_ctx(k)
assert "mic-rain1-sent" not in M.summarize(M.read_ledger(kb.MICRO_LEDGER))[1]
print("PASS only canceled or executed close a micro order")

# ultra 5 and 6. Kalshi's floor (orders and settlements) is read from MICRO_EPOCH (not the genesis line), once per
# MICRO_FLOOR_REFRESH_S; between refreshes only orders since the oldest open one, and nothing while none is open
oq = lambda: [q for q in k.queries if q["path"] == "/portfolio/orders"]   # noqa: E731
kb._micro_kalshi_floor, k.queries, k.orders = None, [], []
ctx = new_ctx(k)
assert [q["min_ts"] for q in k.queries if q["path"] in ("/portfolio/orders", "/portfolio/settlements")][:2] ==     [M.MICRO_EPOCH, M.MICRO_EPOCH], k.queries
oldest = min(float(o["t"]) for o in M.summarize(M.read_ledger(kb.MICRO_LEDGER))[1].values())
new_ctx(k)
assert oq()[-1]["min_ts"] == int(oldest - 60) and len(oq()) == 2, k.queries
lines = M.read_ledger(kb.MICRO_LEDGER)
for c in M.summarize(lines)[1]:          # close everything that is open
    M.append(kb.MICRO_LEDGER, {"ev": "rejected", "coid": c})
new_ctx(k)
assert len(oq()) == 2, k.queries
kb._micro_kalshi_floor["t"] -= kb.MICRO_FLOOR_REFRESH_S + 1          # six hours later: one full read again
new_ctx(k)
assert len(oq()) == 3 and oq()[-1]["min_ts"] == M.MICRO_EPOCH
print("PASS Kalshi floor from MICRO_EPOCH every 6 h; a short window between, no query with nothing open")

# ultra 4. a micro order that reduces only a position the micro budget did not open gets every micro rule;
# one that shrinks what micro orders filled passes (closing is allowed), even with MICRO_PAUSED.flag set
M.append(kb.MICRO_LEDGER, {"ev": "intent", "coid": "mic-rain1-held", "ticker": "KXRAINX-26DEC10-T9",
                           "cost_c": 186, "dir": -1})
M.append(kb.MICRO_LEDGER, {"ev": "final", "coid": "mic-rain1-held", "status": "executed", "filled": 3,
                           "filled_c": 186})
assert M.held(M.read_ledger(kb.MICRO_LEDGER))["KXRAINX-26DEC10-T9"] == -3
ctx = new_ctx(k)
ctx.positions = [{"ticker": "KXRAINX-26DEC10-T9", "position": -3},   # 3 NO bought by micro orders
                 {"ticker": "KXRAINX-26DEC10-T8", "position": -5}]   # 5 NO of the main strategy
open(kb.MICRO_PAUSE_FLAG, "w").close()
close_main = dict(body(ticker="KXRAINX-26DEC10-T8", count=2), side="bid")   # buys YES: shrinks the NO
assert isinstance(send(k, close_main), R.RiskBlocked)
assert not any(x.get("coid") == close_main["client_order_id"] for x in ledger())
close_micro = dict(body(ticker="KXRAINX-26DEC10-T9", count=2), side="bid")
n = len(k.sent)
assert send(k, close_micro) is None and len(k.sent) == n + 1
assert ledger()[-1]["ev"] == "reduce" and ledger()[-1]["delta"] == 2
assert M.held(M.read_ledger(kb.MICRO_LEDGER))["KXRAINX-26DEC10-T9"] == -1
too_big = dict(body(ticker="KXRAINX-26DEC10-T9", count=2), side="bid")    # only 1 micro contract left
assert isinstance(send(k, too_big), R.RiskBlocked)
os.remove(kb.MICRO_PAUSE_FLAG)
print("PASS a micro reduce passes only against a micro position")

# net loss (Dec 9 2026, option A): used = open + unsettled cost + max(0, net of the settled), per idea and in total
G = lambda: {"ev": "genesis", "t": time.time() - 3600}   # noqa: E731
lines = [G(),
         {"ev": "intent", "coid": "mic-rain1-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "idea": "rain1", "ticker": "KXRAINX-A", "cost_c": 186, "dir": -1,
          "t": time.time()},
         {"ev": "final", "coid": "mic-rain1-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "filled": 3, "filled_c": 186}]
assert M.usage(lines)["total"] == 186                             # filled, not settled: full cost
lines.append({"ev": "settle", "idea": "rain1", "ticker": "KXRAINX-A", "result": "no", "payout_c": 300})
assert M.usage(lines)["total"] == 0 and M.usage(lines)["ideas"]["rain1"] == 0    # a win never goes below zero
lines += [{"ev": "intent", "coid": "mic-snow1-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "idea": "snow1", "ticker": "KXSNOWX-B", "cost_c": 200, "dir": -1,
          "t": time.time()},
          {"ev": "final", "coid": "mic-snow1-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "filled": 3, "filled_c": 200},
          {"ev": "settle", "idea": "snow1", "ticker": "KXSNOWX-B", "result": "yes", "payout_c": 0}]
u = M.usage(lines)
assert u["total"] == 200 - 114 and u["ideas"] == {"rain1": 0, "snow1": 200}, u   # winnings offset in the total only
lines.append({"ev": "intent", "coid": "mic-rain1-cccccccccccccccccccccccccccccccc", "idea": "rain1", "ticker": "KXRAINX-C", "cost_c": 150})
assert M.usage(lines)["total"] == 86 + 150                         # winnings never fund open risk
print("PASS used counts the net loss of settled positions; winnings never below zero, never fund open risk")

# settlement read from Kalshi in the engine; the Kalshi floor is an upper bound of the same count
kb_ledger = kb.MICRO_LEDGER
kb.MICRO_LEDGER = os.path.join(d, "net_ledger.jsonl")
with open(kb.MICRO_LEDGER, "w") as f:
    for x in lines[:3]:
        f.write(json.dumps(x) + chr(10))
T = "KXRAINX-A"
k.orders = [{"client_order_id": "mic-rain1-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "ticker": T, "status": "executed", "fill_count": 3,
             "remaining_count": 0, "side": "no", "action": "buy", "no_price": 60, "yes_price": 40}]
k.settlements = []
kb._micro_kalshi_floor, kb._micro_settle_t = None, 0
assert new_ctx(k).micro_base == 186                                # not settled yet
k.settlements = [{"ticker": T, "market_result": "no", "yes_count": 0, "no_count": 3}]
kb._micro_settle_t = 0
ctx = new_ctx(k)
st_line = [x for x in ledger() if x["ev"] == "settle"]
assert len(st_line) == 1 and st_line[0]["payout_c"] == 300, st_line
assert ctx.micro_base == 186, ctx.micro_base                       # the floor read before the settlement still counts
kb._micro_kalshi_floor["t"] -= kb.MICRO_FLOOR_REFRESH_S + 1
ctx = new_ctx(k)
assert ctx.micro_base == 0 and ctx.micro_idea_base["rain1"] == 0, (ctx.micro_base, ctx.micro_idea_base)
fee = lambda n, p: kb.fee_cents(n, p, kb.TAKER_FEE_RATE)   # noqa: E731
seen = kb.micro_orders_from_kalshi(k, 0)
spent = 180 + fee(3, 60)
for sett, want in ((k.settlements[0], spent - 300),                                     # won: net negative
                   (dict(k.settlements[0], no_count=1), spent - 100),                   # account holds 1: payout capped
                   (dict(k.settlements[0], market_result="yes"), spent),                # lost
                   (dict(k.settlements[0], market_result="void"), spent)):              # unknown result: no payout
    floor = M.kalshi_used(seen, {T: {"result": sett["market_result"], "yes": sett["yes_count"],
                                     "no": sett["no_count"]}}, fee)
    assert floor["total"] == max(0, want) and floor["ideas"]["rain1"] == max(0, want), (sett, floor)
k.orders[0].update(side="", action="")                                  # side unreadable: no payout credited
assert M.kalshi_used(kb.micro_orders_from_kalshi(k, 0), {T: {"result": "no", "yes": 0, "no": 3}}, fee)["total"] >= spent
print("PASS settlement read from Kalshi; the Kalshi floor is an upper bound (capped payout, no payout if unsure)")

# 15 USD per idea: an idea at 1400c used blocks a 186c bet; another idea still has room
with open(kb.MICRO_LEDGER, "w") as f:
    f.write(json.dumps(G()) + chr(10))
    f.write(json.dumps({"ev": "intent", "coid": "mic-rain1-dddddddddddddddddddddddddddddddd", "idea": "rain1", "ticker": "KXRAINX-Z",
                        "cost_c": 1400, "t": time.time()}) + chr(10))
k.orders, k.settlements = [{"client_order_id": "mic-rain1-dddddddddddddddddddddddddddddddd", "ticker": "KXRAINX-Z", "status": "resting",
                            "fill_count": 0, "remaining_count": 1, "no_price": 60}], []
M.IDEAS["snow1"] = {"series": {"KXSNOWX"}, "registro": "test", "enabled": True}
kb._micro_kalshi_floor = None
ctx = new_ctx(k)
assert ctx.micro_base == 1400 and ctx.micro_idea_base["rain1"] == 1400
e = send(k, body(count=3))
assert isinstance(e, R.RiskBlocked) and "idea rain1" in str(e), e
snow = dict(body(ticker="KXSNOWX-26DEC10-T1", count=3), client_order_id=M.coid("snow1", "f" * 32))
assert send(k, snow, idea="snow1") is None and ctx.micro_idea_committed["snow1"] == 186
kb.MICRO_LEDGER = kb_ledger
print("PASS 15 USD per idea; another idea keeps its own room")

# ultra 54b, 2: orders as sent (events API: side bid/ask, no action) give their direction, so a win offsets
ask = {"client_order_id": "mic-rain1-" + "e" * 32, "ticker": "KXRAINX-E", "status": "executed", "fill_count": 3,
       "remaining_count": 0, "side": "ask", "no_price": 60, "yes_price": 40}
o = kb.micro_orders_from_kalshi(type("KO", (), {"paged": lambda self, *a: iter([ask])})(), 0)[0]
assert (o["delta"], o["price_c"]) == (-1, 60), o
assert M.kalshi_used([o], {"KXRAINX-E": {"result": "no", "yes": 0, "no": 3}}, fee)["total"] == 0
print("PASS side bid/ask read as the order was sent: the Kalshi floor credits the win")

# ultra 54b, 3: a position with nothing left (fully reduced) or never listed as settled after 14 days is closed
# with no payout, and the settlement query stops asking for it
kb.MICRO_LEDGER = os.path.join(d, "flat_ledger.jsonl")
with open(kb.MICRO_LEDGER, "w") as f:
    for x in (G(),
              {"ev": "intent", "coid": "mic-rain1-" + "1" * 32, "idea": "rain1", "ticker": "KXRAINX-F", "cost_c": 186,
               "dir": -1, "t": time.time()},
              {"ev": "final", "coid": "mic-rain1-" + "1" * 32, "filled": 3, "filled_c": 186},
              {"ev": "reduce", "coid": "mic-rain1-" + "2" * 32, "idea": "rain1", "ticker": "KXRAINX-F", "delta": 3},
              {"ev": "intent", "coid": "mic-rain1-" + "3" * 32, "idea": "rain1", "ticker": "KXRAINX-G", "cost_c": 100,
               "dir": -1, "t": time.time() - 15 * 86400},
              {"ev": "final", "coid": "mic-rain1-" + "3" * 32, "filled": 1, "filled_c": 100}):
        f.write(json.dumps(x) + chr(10))
lines = M.read_ledger(kb.MICRO_LEDGER)
assert M.held(lines) == {t: sum(g["held"] for (_, tt), g in M.usage(lines)["groups"].items() if tt == t)
                         for t in ("KXRAINX-F", "KXRAINX-G")}                     # 4: one count for both
k.orders, k.settlements, k.queries = [], [], []
kb._micro_kalshi_floor, kb._micro_settle_t = {"total": 0, "ideas": {}, "t": time.time()}, 0
ctx = new_ctx(k)
sl = {x["ticker"]: x for x in ledger() if x["ev"] == "settle"}
assert sl["KXRAINX-F"]["result"] == "flat" and sl["KXRAINX-G"]["result"] == "no_settlement", sl
assert all(x["payout_c"] == 0 for x in sl.values()) and ctx.micro_base == 286
assert not [q for q in k.queries if q["path"] == "/portfolio/settlements"], k.queries
kb.MICRO_LEDGER = kb_ledger
print("PASS flat or never settled positions are closed at a full loss; no settlement query keeps growing")

# ultra 54b, 5: the idea is read one way everywhere: mic-<idea>-<32 hex>
assert M.idea_of("mic-rain1-" + "a" * 32) == "rain1" and M.idea_of("mic-rain1-1234-5678") == ""
for bad in ("1234-5678", "A" * 32, "a" * 31):
    try:
        M.coid("rain1", bad)
        raise AssertionError(bad)
    except ValueError:
        pass
kb._micro_kalshi_floor = None
new_ctx(k)
dashed = dict(body(count=1), client_order_id="mic-rain1-1234-5678")
e = send(k, dashed)
assert isinstance(e, R.RiskBlocked) and "32 hex" in str(e), e
print("PASS client_order_id format checked by coid(), idea_of() and the gate alike")

# 14. the ledger can't be written: the order is not sent
kb.MICRO_LEDGER = os.path.join(d, "no_such_dir", "micro_ledger.jsonl")
kb._scan_ctx.micro_base = 0
n = len(k.sent)
assert isinstance(send(k, body(count=1)), R.RiskBlocked) and len(k.sent) == n
print("PASS ledger write failure: not sent")

# 15. normal entries are unchanged by all this
kb._scan_ctx = R.ScanContext(cash=100_000, equity=100_000, exposure=0, resting_cost=0, dd_peak=100_000,
                             day_start=100_000, positions=[], limits=kb.risk_limits())
plain = {"ticker": "KXHIGHNY-26DEC10-B40.5", "side": "ask", "count": "2.00", "price": "0.0300", "post_only": True}
assert kb.submit_order(k, plain) is not None and kb._scan_ctx.micro_committed == 0
kb._scan_ctx = None
M.MICRO_ENABLED, M.IDEAS = False, {}
print("All K-MICRO checks passed.")
