import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""K7: the risk gate changes nothing the engine does today.
Part A: the scenario tests that drive run_once run again with the gate set to BLOCK (risk.ENFORCE);
        they must still pass and the gate must never have objected.
Part B: crafted scans, run with the gate off and with it blocking, must send the same orders:
        orders cancelled by manage_existing before the picks, make_room freeing cash mid loop
        (enough, and not enough), an uncertain order, and the add-on path.
Run:  python tests/test_risk_equivalence.py"""
import datetime as dt, os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")

# ---------------------------------------------------------------- part A
RUNNER = r"""
import os, runpy, sys
sys.path[:0] = [{root!r}, {tests!r}]
import risk
risk.ENFORCE = True
orig, hits = risk.reasons, []
def watch(*a, **k):
    r = orig(*a, **k)
    if r:
        hits.append(r)
    return r
risk.reasons = watch
try:
    runpy.run_path({script!r}, run_name="__main__")
finally:                       # some scenario files end with sys.exit(); report either way
    print("RISK_HITS", len(hits), hits[:3], flush=True)
"""
# Scenario tests whose orders all come from inside run_once. Not here: test_addon, test_location_block
# and test_lease call add_on_spikes or submit_order directly, outside a scan; with the gate blocking
# those calls are refused on purpose (no scan context), and part B covers the add-on path in a scan.
SCENARIOS = ["test_e2e.py", "test_strategy.py", "test_pause_cancel.py", "test_weather_tails_only.py",
             "test_pause_monitoring.py", "test_shadow_late_favorites.py"]
for name in SCENARIOS:
    code = RUNNER.format(root=ROOT, tests=TESTS, script=os.path.join(TESTS, name))
    env = dict(os.environ, ENGINE_DATA_DIR=tempfile.mkdtemp())
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=TESTS, timeout=600)
    last = [l for l in r.stdout.splitlines() if l.startswith("RISK_HITS")]
    assert r.returncode == 0, (name, r.stdout[-1500:], r.stderr[-1500:])
    assert last and last[-1].startswith("RISK_HITS 0 "), (name, last)
    print(f"ok   {name} with the gate blocking: same result, no objection")

# ---------------------------------------------------------------- part B
sys.path[:0] = [ROOT, TESTS]
import requests as _rq  # noqa: E402
_rq.get = _rq.post = lambda *a, **k: (_ for _ in ()).throw(_rq.ConnectionError("offline test"))
import engine as kb  # noqa: E402
import risk  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402
kb.DRY_RUN = False
kb.time.sleep = lambda s: None
FILES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "LOCATION_FLAG", "SETTLE_FILE", "FILL_FILE",
         "FEATURE_FILE", "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE",
         "PRED_FILE", "BOOK_FILE", "QUEUE_FILE")
kb.record_features = lambda *a, **k: None


def cand(t, score=1.0, price=97):
    return {"ticker": t, "event": t, "game": t, "series": t.split("-")[0], "price": price, "net": 0.03,
            "fee_rate": 0.0, "clv": None, "days": 1, "score": score, "title": t, "features": {}, "market": {},
            "mtype": "financial", "ends": kb.now() + dt.timedelta(hours=10), "reason": "ok", "yes_mid": 100 - price,
            "book": None, "shard": 0}


def resting(oid, t, count, no_price):
    return {"order_id": oid, "ticker": t, "remaining_count": count, "no_price": no_price, "side": "ask",
            "status": "resting"}


class Fake:
    def __init__(self, uncertain=()):
        self.posts, self.deletes, self.uncertain = [], [], set(uncertain)

    def req(self, method, path, params=None, body=None):
        if method == "POST":
            self.posts.append((body["ticker"], body["count"], body["price"], body.get("time_in_force")))
            if body["ticker"] in self.uncertain:
                raise kb.OrderUncertain("503")
            return {"order_id": "o" + body["ticker"], "fill_count": 0}
        if method == "DELETE":
            self.deletes.append(path.rsplit("/", 1)[-1])
            return {}
        if path.startswith("/markets/"):
            return {"market": {"yes_bid": 25, "yes_ask": 27}}
        return {}

    def paged(self, path, key, params):
        return iter([])


def scan(snapshot, after_manage, candidates, scores=None, uncertain=(), gate="off", extra_state=None):
    """One run_once with a fixed account. gate: "off" (no checks at all) or "block" (risk.ENFORCE).
    Returns (posts, deletes, objections)."""
    d = tempfile.mkdtemp()
    for name in FILES:
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d
    st = {"peak_equity_c": snapshot[1], "series_cat": {}}
    st.update(extra_state or {})
    if scores:
        st["order_score"] = dict(scores)
    kb.save_state(st)
    kb.account_snapshot = lambda k: (snapshot[0], snapshot[1], list(snapshot[2]), list(snapshot[3]))
    kb.manage_existing = lambda k, st, rest, cancel_old=True: [o for o in rest if o["order_id"] in after_manage]
    kb.find_candidates = lambda *a, **kw: [dict(c) for c in candidates]
    kb.shard_balances = lambda k, cash: {0: cash}
    hits = []
    orig = risk.reasons

    def watch(*a, **k):
        r = orig(*a, **k)
        if r:
            hits.append(r)
        return r
    risk.reasons = (lambda *a, **k: []) if gate == "off" else watch
    risk.ENFORCE = gate == "block"
    try:
        f = Fake(uncertain)
        kb.run_once(f)
    finally:
        risk.reasons, risk.ENFORCE = orig, False
    return f.posts, f.deletes, hits


def same(label, *args, **kw):
    off = scan(*args, gate="off", **kw)
    on = scan(*args, gate="block", **kw)
    assert off[:2] == on[:2], (label, off[:2], on[:2])
    assert on[2] == [], (label, on[2])
    print(f"ok   {label}: {len(on[0])} orders, {len(on[1])} cancels, identical with the gate blocking")
    return on


# 1. orders cancelled by manage_existing before the picks: the gate must not count them.
#    $40 equity and cash; three old orders worth $27 that manage_existing cancels; three new picks.
old = [resting("a", "KXOLD-1", 9, 100), resting("b", "KXOLD-2", 9, 100), resting("c", "KXOLD-3", 9, 100)]
posts, _, _ = same("cancelled before the picks", (4000, 4000, [], old), set(),
                   [cand("KXAAA-1"), cand("KXBBB-1"), cand("KXCCC-1")])
assert [p[0] for p in posts] == ["KXAAA-1", "KXBBB-1", "KXCCC-1"], posts
c = risk.ScanContext(cash=4000, equity=4000, exposure=0, resting_cost=2700, dd_peak=4000, day_start=4000,
                     positions=[], limits=kb.risk_limits())
c.commit(97); c.commit(97)
assert risk.reasons({}, c, cost_c=97, now=c.created, dry_run=False, paused=False,
                    location_blocked=False, reducing=False), "a context built before the cancels would be stricter"

# 2. make_room frees enough cash mid loop: the pick goes out, with and without the gate.
#    $40 equity, $5 cash, two worse resting orders of 2 x 97c; reserve 120c leaves no room until one is cancelled.
worse = [resting("w1", "KXWORSE-1", 2, 97), resting("w2", "KXWORSE-2", 2, 97)]
posts, deletes, _ = same("make_room frees enough", (500, 4000, [], worse), {"w1", "w2"},
                         [cand("KXBEST-1", score=10.0)], scores={"KXWORSE-1": 1.0, "KXWORSE-2": 2.0})
assert [p[0] for p in posts] == ["KXBEST-1"] and deletes == ["w1"], (posts, deletes)

# 3. make_room cannot free enough (the resting orders score better): nothing goes out either way.
posts, deletes, _ = same("make_room frees too little", (500, 4000, [], worse), {"w1", "w2"},
                         [cand("KXBEST-1", score=1.0)], scores={"KXWORSE-1": 5.0, "KXWORSE-2": 5.0})
assert posts == [] and deletes == [], (posts, deletes)

# 4. an uncertain order counts like a placed one, for run_once and for the gate.
posts, _, _ = same("uncertain order counted", (4000, 4000, [], []), set(),
                   [cand("KXAAA-1"), cand("KXBBB-1"), cand("KXCCC-1")], uncertain={"KXAAA-1"})
assert [p[0] for p in posts] == ["KXAAA-1", "KXBBB-1", "KXCCC-1"], posts

# 5. at risk cap reached inside the scan: run_once stops at the same pick with or without the gate.
pos = [{"ticker": "KXHELD-1", "position_fp": "-26.00", "market_exposure_dollars": "25.50"}]
posts, _, _ = same("at risk cap inside the scan", (4000, 4000, pos, []), set(),
                   [cand(f"KXP{i}-1") for i in range(5)])
assert 0 < len(posts) < 5, posts

# 6. the add-on path inside a scan (add-ons on): same add-on with the gate blocking.
kb.rules.WEATHER_TAILS_ONLY = False
held = [{"ticker": "KXHIGHNY-26DEC07-B40.5", "position_fp": "-10.00", "market_exposure_dollars": "9.60"}]
orig_paged = Fake.paged
Fake.paged = lambda self, path, key, params: iter([])
st_tickers = ["KXHIGHNY-26DEC07-B40.5"]
_save = kb.save_state


def seed_state(st, **kw):
    st.setdefault("engine_tickers", list(st_tickers))
    _save(st, **kw)


kb.save_state = seed_state
posts, _, _ = same("add-on inside a scan", (20000, 25000, held, []), set(), [])
kb.save_state = _save
kb.rules.WEATHER_TAILS_ONLY = True
assert [p for p in posts if p[3] == "immediate_or_cancel"], posts
# 7. daily stop, then recovery the same day: run_once recomputes the stop from equity every scan and
#    buys again once equity is back above 85% of the day start; the gate must not keep the day closed.
today = kb.now().astimezone(kb.ET).date().isoformat()
stopped_earlier = {"day": today, "day_start_equity_c": 4000, "day_stopped": True}
posts, _, _ = same("daily stop then recovery, same day", (4000, 4000, [], []), set(),
                   [cand("KXAAA-1"), cand("KXBBB-1")], extra_state=stopped_earlier)
assert [p[0] for p in posts] == ["KXAAA-1", "KXBBB-1"], posts
posts, _, _ = same("daily stop still on", (3400, 3400, [], []), set(),           # 85% of 4000: still stopped
                   [cand("KXAAA-1")], extra_state=stopped_earlier)
assert posts == [], posts

# 8. the scan context is cleared when run_once ends, also when it fails
assert kb._scan_ctx is None
_fc = kb.find_candidates
kb.find_candidates = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("scan broke"))
try:
    scan((4000, 4000, [], []), set(), [])
except RuntimeError:
    pass
kb.find_candidates = _fc
assert kb._scan_ctx is None, "context left behind after a failed scan"

# 9. log only mode: a bug inside the gate lets the order go and is logged; blocking mode fails closed
d = tempfile.mkdtemp(); kb.LOG_FILE = os.path.join(d, "log.csv")
_rg = kb.risk_gate
kb.risk_gate = lambda *a, **k: 1 / 0
f = Fake()
kb.submit_order(f, {"ticker": "KXAAA-1", "side": "ask", "count": "1.00", "price": "0.0300"})
assert f.posts and "risk_gate_error" in open(kb.LOG_FILE).read(), f.posts
risk.ENFORCE = True
try:
    kb.submit_order(Fake(), {"ticker": "KXAAA-1", "side": "ask", "count": "1.00", "price": "0.0300"})
    raise SystemExit("blocking mode sent an order past a broken gate")
except risk.RiskBlocked as e:       # raised as a refused order, the bug kept as its cause
    assert isinstance(e.__cause__, ZeroDivisionError), repr(e.__cause__)
finally:
    risk.ENFORCE = False
    kb.risk_gate = _rg
print("All risk gate equivalence checks passed.")
