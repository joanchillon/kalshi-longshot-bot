import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""A1 (plan parada_sin_github): with no sync for SYNC_STALE_MIN (70) minutes the engine stops opening
entries by itself: resting entries are cancelled, no new orders, no amends, the K7 gate refuses entries,
no PAUSED.flag is written; it lifts at the next sync. The clock is the last sync seen, persisted, so a
restart does not reset it; with none known it counts from the process start.
Run:  python tests/test_sync_stale.py"""
import csv, datetime as dt, json, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_e2e.py"), encoding="utf-8").read()
g = {"__file__": os.path.join(HERE, "test_e2e.py"), "__name__": "e2e_setup"}
exec(compile(src[:src.index("ex_addon = set()")], "test_e2e_setup", "exec"), g)   # same fake exchange and setup
kb, Exchange = g["kb"], g["Exchange"]
kb.ARMS_FILE = os.path.join(g["tmp"], "order_arms.csv")
kb.QUEUE_FILE = os.path.join(g["tmp"], "queue.csv")
import server  # noqa: E402   (after the e2e setup: server points kb's files at its own folder)

for name in ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "FILL_FILE",
             "FEATURE_FILE", "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE"):
    setattr(kb, name, os.path.join(g["tmp"], name.lower() + ".csv"))
kb.DRY_RUN = False


def rows(action):
    if not os.path.exists(kb.LOG_FILE):
        return []
    with open(kb.LOG_FILE, newline="") as f:
        return [r for r in csv.reader(f) if len(r) > 1 and r[1] == action]


assert server.SYNC_STALE_MIN == 70, "the value Joan approved on Dec 9 2026"
now = time.time()

# 1. clock: a sync is noted and persisted; a restart reads it back; none known -> process start
server.note_sync(now - 10 * 60)
assert json.load(open(server.SYNC_SEEN_FILE))["t"] == now - 10 * 60
server.STATUS.pop("sync_seen", None)
assert server.load_sync_seen() == now - 10 * 60          # a restart keeps the clock
os.remove(server.SYNC_SEEN_FILE)
server.STATUS["started"] = now - 5
assert server.load_sync_seen() == now - 5                 # nothing known: from the start
print("PASS clock persisted across restarts, from the start when none is known")

# 2. stale after 70 min, logged once; fresh again after a sync, logged once
server.STATUS.pop("sync_seen", None)
server.note_sync(now - 69 * 60)
assert server.check_sync_stale(now) is False and not kb.SYNC_STALE
server.note_sync(now - 71 * 60)
assert server.check_sync_stale(now) is True and kb.SYNC_STALE
assert server.check_sync_stale(now) is True
assert len(rows("sync_stale_pause")) == 1
server.STATUS.pop("sync_seen", None)                     # restart while stale: still stale
assert server.check_sync_stale(now) is True
server.note_sync(now)
assert server.check_sync_stale(now) is False and not kb.SYNC_STALE
assert len(rows("sync_stale_clear")) == 1
print("PASS on after 70 min, off at the next sync, a restart does not reset it")

# 3. a scan while stale: resting entries cancelled, nothing new, no PAUSED.flag, gate refuses entries
ex = Exchange(25000)
kb.save_state({"series_cat": {}})
kb.run_once(ex)
placed = dict(ex.orders)
assert placed, "picks while the sync is fresh"
kb.SYNC_STALE = True
kb.AMEND_RENEW_PCT = 50
for o in ex.orders.values():                             # orders about to expire: amend arm would renew
    o["created_time"] = (kb.now() - dt.timedelta(minutes=25)).isoformat()
    o["expiration_time"] = (kb.now() + dt.timedelta(minutes=5)).isoformat()
ex.calls.clear()
kb.run_once(ex)
assert not ex.orders, f"entries cancelled while stale: {list(ex.orders)}"
assert not [p for m, p in ex.calls if m == "POST"], "no new order and no amend while stale"
assert not os.path.exists(kb.PAUSE_FLAG), "A1 is not PAUSED.flag"
kb._scan_ctx = kb.risk.ScanContext(cash=10_000, equity=10_000, exposure=0, resting_cost=0, dd_peak=10_000,
                                   day_start=10_000, positions=[], limits=kb.risk_limits())
why = kb.risk.reasons({"ticker": "X"}, kb._scan_ctx, cost_c=100, now=time.time(), dry_run=False,
                      paused=os.path.exists(kb.PAUSE_FLAG) or kb.SYNC_STALE, location_blocked=False, reducing=False)
assert any("PAUSED" in w for w in why), why
kb._scan_ctx = None
print("PASS stale scan: entries cancelled, no new orders or amends, no flag file, gate refuses")

# 4. sync back: picks resume
kb.SYNC_STALE = False
kb.AMEND_RENEW_PCT = 0
kb.run_once(ex)
assert ex.orders, "entries again once a sync arrived"
print("PASS sync back: entries resume")
print("All sync stale checks passed.")
