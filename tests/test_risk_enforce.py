import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""K7 blocking mode: a bug inside the gate (any exception) is logged as risk_gate_error and raised as
RiskBlocked, a RuntimeError, so the scan's own error handling catches it like any refused order instead
of crashing the scan; a limit breach is a risk_block row; both are alert actions of the sync.
Run:  python tests/test_risk_enforce.py"""
import csv, os, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402
_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402

kb.DRY_RUN = False
assert kb.risk.ENFORCE is True
kb.LOG_FILE = os.path.join(_tf.mkdtemp(), "log.csv")
sent = []


class K:
    def req(self, method, path, params=None, body=None):
        sent.append(path)
        return {"order_id": "x"}


def rows(action):
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE, newline="") as f:
        return [r for r in csv.reader(f) if len(r) > 1 and r[1] == action]


body = {"ticker": "KXHIGHNY-26DEC09-B40.5", "side": "ask", "count": "2.00", "price": "0.0300", "post_only": True}
kb._scan_ctx = kb.risk.ScanContext(cash=10_000, equity=10_000, exposure=0, resting_cost=0, dd_peak=10_000,
                                   day_start=10_000, positions=[], limits=kb.risk_limits())

# 1. a bug in the gate: RiskBlocked (a RuntimeError), logged, nothing sent
orig = kb.risk.reasons
kb.risk.reasons = lambda *a, **k: {}["boom"]
try:
    kb.submit_order(K(), body)
    raised = None
except Exception as e:
    raised = e
kb.risk.reasons = orig
assert isinstance(raised, kb.risk.RiskBlocked) and isinstance(raised, RuntimeError), repr(raised)
assert isinstance(raised.__cause__, KeyError)
assert sent == [] and len(rows("risk_gate_error")) == 1
print("PASS gate bug: risk_gate_error row, RiskBlocked raised, nothing sent")

# 2. a limit breach: risk_block row, nothing sent
kb._scan_ctx.new_orders = kb.MAX_NEW_ORDERS_PER_RUN
try:
    kb.submit_order(K(), body)
    raised = None
except Exception as e:
    raised = e
assert isinstance(raised, kb.risk.RiskBlocked) and sent == [] and len(rows("risk_block")) == 1
print("PASS limit breach: risk_block row, nothing sent")

# 3. both are alert actions in the sync
rr = open(os.path.join(os.path.dirname(kb.__file__), "remote_run.py"), encoding="utf-8").read()
start = rr.index("ALERT_ACTIONS = {")
alerts = rr[start:rr.index("}", start)]
assert '"risk_block":' in alerts and '"risk_gate_error":' in alerts
kb._scan_ctx = None
print("All K7 blocking checks passed.")
