import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""limit_skip rows (amend score, condition (b) of the Validator): while the amend arm runs, a pick
dropped by a money or count limit is logged once an hour per ticker and limit; with the arm off
(AMEND_RENEW_PCT 0) nothing new is logged. Also: an amend with no clear answer is not an
ORDER_UNCERTAIN alert (it only moves an existing order's expiry), a new order still is.
Run:  python tests/test_limit_skip.py"""
import csv, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_e2e.py"), encoding="utf-8").read()
g = {"__file__": os.path.join(HERE, "test_e2e.py"), "__name__": "e2e_setup"}
exec(compile(src[:src.index("ex_addon = set()")], "test_e2e_setup", "exec"), g)   # same fake exchange and setup
kb, Exchange = g["kb"], g["Exchange"]
kb.ARMS_FILE = os.path.join(g["tmp"], "order_arms.csv")
kb.QUEUE_FILE = os.path.join(g["tmp"], "queue.csv")


def rows(action):
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE, newline="") as f:
        return [r for r in csv.reader(f) if len(r) > 1 and r[1] == action]


kb.MAX_NEW_ORDERS_PER_RUN = 3        # few orders per scan, so the count limit is hit

# 1. arm off: the same limits are hit, nothing is logged
kb.AMEND_RENEW_PCT = 0
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
assert len(ex.orders) == 3, len(ex.orders)
assert not rows("limit_skip"), rows("limit_skip")[:3]
print("PASS arm off: no limit_skip rows")

# 2. arm on: every candidate left after the count limit is logged with its limit
kb.AMEND_RENEW_PCT = 50
kb._limit_logged.clear()
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
got = rows("limit_skip")
assert got, "limit_skip rows expected"
limits = {r[7] for r in got}
assert "max_new_orders" in limits, limits
placed = {o["ticker"] for o in ex.orders.values()}
assert not placed & {r[2] for r in got}, "a placed pick is never a limit_skip"
assert all(r[3] for r in got), "the price is logged"
print(f"PASS arm on: {len(got)} rows, limits {sorted(limits)}")

# 3. once an hour per ticker and limit: the next scan adds no repeat
n = len(got)
kb.run_once(ex)
again = rows("limit_skip")
keys = [(r[2], r[7]) for r in again]
assert len(keys) == len(set(keys)), "a ticker and limit is logged once an hour"
print(f"PASS dedup: {n} -> {len(again)} rows, no repeats")

# 4. an amend with no clear answer: no ORDER_UNCERTAIN alert row; a new order still gets one


class Resp:
    status_code, text = 503, '{"error":{"code":"service_unavailable"}}'

    def json(self):
        return json.loads(self.text)


class Session:
    def request(self, *a, **k):
        return Resp()


k = object.__new__(kb.Kapp)
k.key_id, k.s = "test", Session()
k._headers = lambda m, p: {}
before = len(rows("ORDER_UNCERTAIN"))
try:
    k.req("POST", "/portfolio/events/orders/abc/amend", body={"ticker": "KXHIGHNY-26DEC09-B40.5"})
except kb.OrderUncertain:
    pass
assert len(rows("ORDER_UNCERTAIN")) == before, "an amend is not an ORDER_UNCERTAIN alert"
try:
    k.req("POST", "/portfolio/events/orders", body={"ticker": "KXHIGHNY-26DEC09-B40.5"})
except kb.OrderUncertain:
    pass
assert len(rows("ORDER_UNCERTAIN")) == before + 1, "a new order still is"
print("PASS amend 503: no alert row; new order 503: ORDER_UNCERTAIN")
print("All limit_skip checks passed.")
