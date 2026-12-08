import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Renew by amend through the whole scan (run_once) on the fake exchange of test_e2e.py: at 0% the
scan never amends; at 50% an amend arm order about to expire, still a pick at the same price, gets an
expiry only amend instead of a new order, and control orders are left alone.
Run:  python tests/test_amend_e2e.py"""
import datetime as dt, os

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_e2e.py"), encoding="utf-8").read()
g = {"__file__": os.path.join(HERE, "test_e2e.py"), "__name__": "e2e_setup"}
exec(compile(src[:src.index("ex_addon = set()")], "test_e2e_setup", "exec"), g)   # same fake exchange and setup
kb, Exchange = g["kb"], g["Exchange"]
kb.ARMS_FILE = os.path.join(g["tmp"], "order_arms.csv")
kb.QUEUE_FILE = os.path.join(g["tmp"], "queue.csv")


class Ex(Exchange):
    def req(self, method, path, params=None, body=None):
        if method == "POST" and path.endswith("/amend"):
            oid = path.split("/")[-2]
            o = self.orders[oid]
            assert set(body) == {"ticker", "side", "count", "expiration_time"}, body
            assert body["ticker"] == o["ticker"] and float(body["count"]) == o["remaining_count"], body
            o["expiration_time"] = dt.datetime.fromtimestamp(body["expiration_time"], dt.timezone.utc).isoformat()
            self.calls.append((method, path))
            return {"order_id": oid, "ts_ms": 1}
        return super().req(method, path, params, body)


def age(ex, created_min, left_min):
    now = kb.now()
    for o in ex.orders.values():
        o["created_time"] = (now - dt.timedelta(minutes=created_min)).isoformat()
        o["expiration_time"] = (now + dt.timedelta(minutes=left_min)).isoformat()


def amends(ex):
    return [p for m, p in ex.calls if p.endswith("/amend")]


# 1. off (0%): orders near expiry are never amended
kb.AMEND_RENEW_PCT = 0
ex = Ex(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
first = {o["order_id"]: o["ticker"] for o in ex.orders.values()}
assert first, "the fake exchange should get picks"
age(ex, 25, 5)
ex.calls.clear()
kb.run_once(ex)
assert not amends(ex), amends(ex)
print("PASS off: no amend")

# 2. 50%: amend arm orders near expiry are amended once, control ones are not; no new order on them
kb.AMEND_RENEW_PCT = 50
ex = Ex(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
tick = {o["order_id"]: o["ticker"] for o in ex.orders.values()}
arm = {oid: kb.order_arm(t) for oid, t in tick.items()}
assert "amend" in arm.values() and "control" in arm.values(), arm
age(ex, 25, 5)
ex.calls.clear()
kb.run_once(ex)
done = {p.split("/")[-2] for p in amends(ex)}
want = {oid for oid, a in arm.items() if a == "amend"}
assert done == want, (done, want)
assert set(ex.orders) >= set(tick), "no order was replaced"
print(f"PASS 50%: {len(done)} amend arm orders renewed, {len(tick) - len(done)} control left alone")

# 3. after the amend: the amend arm orders survive the 30 min age check, control ones are cancelled
age_c = kb.now() - dt.timedelta(minutes=35)
for oid, o in ex.orders.items():
    o["created_time"] = age_c.isoformat()
    if oid not in done:
        o["expiration_time"] = (kb.now() - dt.timedelta(minutes=1)).isoformat()
ex.calls.clear()
kb.run_once(ex)
cancelled = {p.split("/")[-1] for m, p in ex.calls if m == "DELETE"}
assert want.isdisjoint(cancelled), cancelled & want
assert (set(tick) - want) <= cancelled, (set(tick) - want) - cancelled
print("PASS amended orders kept, control orders cancelled at 30 min")
print("All amend e2e checks passed.")
