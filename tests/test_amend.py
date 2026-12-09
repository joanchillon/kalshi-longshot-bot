import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Renew by amend (amend arm of K-ADV, plan amend_cola, Joan Dec 8 2026): off at 0%, a stable 50/50
split by ticker, expiry only amends through submit_order, never resent, and order_arms.csv rows.
Run:  python tests/test_amend.py"""
import csv, datetime as dt, os, sys, tempfile, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402

_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
kb.risk.ENFORCE = False   # calls order paths outside a scan to test something else; the gate itself: test_risk*.py
from lease_for_tests import grant; grant(kb)  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


d = tempfile.mkdtemp()
for name in ("LOG_FILE", "ORDERS_FILE", "ARMS_FILE", "QUEUE_FILE", "PAUSE_FLAG"):
    setattr(kb, name, os.path.join(d, name.lower() + ".csv"))
logged = []
kb.log = lambda row: logged.append(row)
kb.DRY_RUN = False

# 1. off by default: no arm, and stale orders are cancelled by age exactly as before
check("default is off", kb._pct(os.environ.get("AMEND_RENEW_PCT", "0")) == 0 and kb._pct("") == 0
      and kb._pct("abc") == 0 and kb._pct("150") == 100 and kb._pct(" 50 ") == 50)
kb.AMEND_RENEW_PCT = 0
check("no arm while off", kb.order_arm("KXHIGHNY-26DEC09-T40") == "")


class K:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path, body))
        if self.fail:
            raise self.fail
        return {"order_id": path.split("/")[-2] if path.endswith("/amend") else "x", "ts_ms": 1}

    def paged(self, path, key, params):
        return []


def iso(minutes):
    return (kb.now() + dt.timedelta(minutes=minutes)).isoformat()


old = {"order_id": "o1", "ticker": "KXHIGHNY-26DEC09-T40", "created_time": iso(-40),
       "expiration_time": iso(+20), "no_price_dollars": "0.9500"}
k = K()
left = kb.cancel_stale(k, [dict(old)])
check("off: a 40 min old order is cancelled even with a later expiry", left == [] and k.calls
      and k.calls[0][0] == "DELETE")

# 2. 50%: stable split by hash, close to half
kb.AMEND_RENEW_PCT = 50
tickers = [f"KXHIGH{c}-26DEC{d:02d}-T{t}" for c in ("NY", "CHI", "MIA", "AUS", "DEN", "LAX", "PHIL")
           for d in range(1, 31) for t in (40, 50, 60)]
arms = [kb.order_arm(t) for t in tickers]
share = arms.count("amend") / len(arms)
check("arms are amend or control", set(arms) == {"amend", "control"})
check("about half amend", 0.42 < share < 0.58, share)
check("arm is stable", [kb.order_arm(t) for t in tickers] == arms)
amend_t = next(t for t in tickers if kb.order_arm(t) == "amend")
control_t = next(t for t in tickers if kb.order_arm(t) == "control")

# 3. cancel_stale: an amended order of the amend arm lives to its own expiry; control as before
k = K()
o_a = dict(old, order_id="a", ticker=amend_t)
o_c = dict(old, order_id="c", ticker=control_t)
o_a_dead = dict(old, order_id="ad", ticker=amend_t, expiration_time=iso(-1))
left = kb.cancel_stale(k, [o_a, o_c, o_a_dead])
check("amend arm kept until its expiry", [o["order_id"] for o in left] == ["a"], left)
check("control and expired amend cancelled", sorted(c[1].split("/")[-1] for c in k.calls) == ["ad", "c"], k.calls)

check("expiry: ISO, unix seconds, missing", kb.order_expiry({"expiration_time": "2026-12-09T10:00:00Z"})
      == dt.datetime(2026, 12, 9, 10, tzinfo=dt.timezone.utc)
      and kb.order_expiry({"expiration_time": 1765274400}) is not None
      and kb.order_expiry({}) is None and kb.order_expiry({"expiration_time": "junk"}) is None)

# 4. renew_order: expiry only, same total count, no price, through submit_order (lease, gate)
st = {"orders_open": {"a": {"ticker": amend_t, "price": 95, "count": 6, "placed": iso(-25), "arm": "amend"}}}
resting = dict(o_a, fill_count_fp="2.00", remaining_count_fp="4.00")
k = K()
t0 = time.time()
ok = kb.renew_order(k, st, resting)
m, path, body = k.calls[0]
check("renewed", ok and len(k.calls) == 1)
check("amend path", m == "POST" and path == "/portfolio/events/orders/a/amend", path)
check("body: ticker, side ask, total count, new expiry, no price",
      set(body) == {"ticker", "side", "count", "expiration_time"} and body["side"] == "ask"
      and body["count"] == "6.00" and abs(body["expiration_time"] - (t0 + kb.ORDER_LIFETIME_MIN * 60)) < 5, body)
check("renewals counted", st["orders_open"]["a"]["renewals"] == 1)
check("amend logged", any(r[0] == "amend" for r in logged))

# 5. failures: never resent, NO_OP and 404 are not errors, 3 errors a day (unclear answers too) stop amending
for exc, tag in ((kb.OrderUncertain("POST amend: no answer"), "amend_uncertain"),
                 (RuntimeError("POST x -> 400: {\"code\":\"AMEND_ORDER_NO_OP\"}"), "amend_noop"),
                 (RuntimeError("POST x -> 404: not found"), "amend_gone")):
    k = K(fail=exc); logged.clear()
    check(f"{tag}: one call, not renewed", kb.renew_order(k, st, resting) is False and len(k.calls) == 1
          and logged and logged[-1][0] == tag, logged)
check("only the unclear answer counts toward the daily stop (no silent 5xx loop)",
      sum(st.get("amend_errors", {}).values()) == 1, st.get("amend_errors"))
for i in range(2):
    kb.renew_order(K(fail=RuntimeError("POST x -> 400: bad")), st, resting)
check("amend_off after 3 errors", any(r[0] == "amend_off" for r in logged))
k = K()
check("no more amends that day", kb.renew_order(k, st, resting) is False and k.calls == [])
st["amend_errors"] = {}

# 6. paused: nothing sent
open(kb.PAUSE_FLAG, "w").close()
k = K()
check("paused: no amend", kb.renew_order(k, st, resting) is False and k.calls == [])
os.remove(kb.PAUSE_FLAG)

# 7. the gate: an amend costs nothing new and does not count as a new order
check("gate cost 0 for amend", kb.risk_gate(body, kind="amend")[0] == 0)

# 8. order_arms.csv: one row per finished order with its arm; order_outcomes.csv header unchanged
st = {"orders_open": {"a": {"ticker": amend_t, "price": 95, "count": 6, "placed": iso(-60), "arm": "amend",
                            "renewals": 2},
                      "c": {"ticker": control_t, "price": 95, "count": 6, "placed": iso(-40), "arm": "control"},
                      "z": {"ticker": control_t, "price": 95, "count": 6, "placed": iso(-40)}}}


class KT(K):
    def req(self, method, path, params=None, body=None):
        return {"order": {"status": "canceled", "fill_count_fp": "0.00", "last_update_time": iso(0)}}


kb.track_orders(KT(), st, [])
arms_rows = list(csv.DictReader(open(kb.ARMS_FILE)))
check("arm rows", sorted((r["order_id"], r["arm"], r["renewals"]) for r in arms_rows)
      == [("a", "amend", "2"), ("c", "control", "0")], arms_rows)
check("order_outcomes header unchanged", next(csv.reader(open(kb.ORDERS_FILE))) == kb.ORDERS_FIELDS
      and "arm" not in kb.ORDERS_FIELDS)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
if failed:
    sys.exit(1)
print("All amend checks passed.")
