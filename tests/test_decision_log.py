import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Decision log (log only, fase B del banco de pruebas): one decision_log.csv row per candidate the
scan sized, sent or skipped, with the account numbers the scan used. Checks the rows match the orders
sent, skips are kept once an hour, the gate's reasons are written ([] when it let the order go), and
that the log never changes what the engine does, even when writing it fails.
Run:  python tests/test_decision_log.py"""
import copy, csv, json, os, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_e2e.py"), encoding="utf-8").read()
g = {"__file__": os.path.join(HERE, "test_e2e.py"), "__name__": "e2e_setup"}
exec(compile(src[:src.index("ex_addon = set()")], "test_e2e_setup", "exec"), g)   # same fake exchange and setup
kb, Exchange, DAY = g["kb"], g["Exchange"], g["DAY"]
risk = kb.risk

kb.MAX_PER_SETTLE_DATE = 0.075          # so some picks are skipped by the date cap
kb.DECISION_FILE = os.path.join(tempfile.mkdtemp(), "decision_log.csv")


def rows():
    if not os.path.exists(kb.DECISION_FILE):
        return []
    with open(kb.DECISION_FILE, newline="") as f:
        return list(csv.DictReader(f))


def reset():
    if os.path.exists(kb.DECISION_FILE):
        os.remove(kb.DECISION_FILE)
    kb._decision_logged.clear()
    del kb._decision_pending[:]


# 1. one "sent" row per order placed, with the account numbers and the order body
reset()
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
r = rows()
sent = [x for x in r if x["outcome"] == "sent"]
assert sent and len(sent) == len(ex.orders), (len(sent), len(ex.orders))
assert {x["order_id"] for x in sent} == set(ex.orders), "order ids match the exchange"
assert set(r[0]) == set(kb.DECISION_FIELDS)
for x in sent:
    body = json.loads(x["body"])
    assert body["ticker"] == x["ticker"] and int(x["count"]) >= 1
    assert json.loads(x["risk_reasons"]) == [], x["risk_reasons"]      # the gate let it go
    assert 0 <= float(x["fee_rate"]) < 0.2, x["fee_rate"]              # the series fee rate used
    assert int(x["cost_c"]) == kb.order_cost_c(body, float(x["fee_rate"]))   # cost includes the fee
    assert int(x["equity_c"]) > 0 and x["cash_c"] and x["spendable_c"] and x["date_cap_c"]
    assert x["frac"] and x["pick_budget_c"] and x["date"]
print(f"PASS {len(sent)} sent rows match the orders, with fee, cost, account and empty reasons")

# 2. skips are logged with the reason; the date cap rows carry the sized order
caps = [x for x in r if x["outcome"] == "date_cap"]
assert caps, "this setup skips picks by the date cap"
for x in caps:
    assert int(x["date_risk_c"]) + int(x["cost_c"]) > int(x["date_cap_c"]), x
    assert json.loads(x["body"])["ticker"] == x["ticker"] and x["risk_reasons"] == ""
print(f"PASS {len(caps)} date_cap rows show date risk + cost over the cap")

# 3. a second scan right away: no repeated skip rows (once an hour per ticker and reason)
n_skip = sum(1 for x in r if x["outcome"] not in ("sent", "dry_run", "risk_block", "error", "uncertain"))
kb.run_once(ex)
n_skip2 = sum(1 for x in rows() if x["outcome"] not in ("sent", "dry_run", "risk_block", "error", "uncertain"))
assert n_skip2 == n_skip, (n_skip, n_skip2)
print("PASS skips are kept once an hour")

# 4. the gate refuses: a risk_block row with the gate's reasons, and no order
reset()
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
real = risk.reasons
risk.reasons = lambda *a, **k: ["test reason"]
try:
    kb.run_once(ex)
finally:
    risk.reasons = real
blocks = [x for x in rows() if x["outcome"] == "risk_block"]
assert risk.ENFORCE and blocks and not ex.orders, (len(blocks), len(ex.orders))
assert all(json.loads(x["risk_reasons"]) == ["test reason"] for x in blocks)
print("PASS a blocked order logs risk_block with the gate's reasons")


# 5. the log never changes what the engine does: same orders with it on, off, or failing to write
def orders_with(setup):
    reset()
    ex = Exchange(25000)
    kb.save_state({"series_cat": {}})
    setup()
    try:
        kb.run_once(ex)
    finally:
        kb.DECISION_LOG_ON, kb.DECISION_FILE = True, saved_file
    return sorted((o["ticker"], o["no_price"], o["remaining_count"]) for o in ex.orders.values())


saved_file = kb.DECISION_FILE
on = orders_with(lambda: None)
off = orders_with(lambda: setattr(kb, "DECISION_LOG_ON", False))
broken_dir = tempfile.mkdtemp()                       # a folder where the file should be: writing fails
broken = orders_with(lambda: setattr(kb, "DECISION_FILE", broken_dir))
bad_audit = copy.deepcopy(on)
real_log = kb.log_decision
kb.log_decision = lambda row: 1 / 0                   # a bug inside the log itself
try:
    bad_audit = orders_with(lambda: None)
finally:
    kb.log_decision = real_log
assert on and on == off == broken == bad_audit, (on, off, broken, bad_audit)
print(f"PASS the same {len(on)} orders with the log on, off, unwritable or broken")
print("All decision log checks passed.")
