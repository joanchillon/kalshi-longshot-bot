"""Weather tails brake (tails_brake.py): each rule just under and just over its limit, trips once for
the same facts, re-arms only after Joan's ack (and a new loss for b and d), counts only the engine's
weather tails, never deletes the pause flag or sets ack (AST), no data never pauses, and remote_run
turns TAILS_STOP into an alert. Offline.
Run:  python tests/test_tails_brake.py"""
import ast, json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tails_brake as b  # noqa: E402

PREFIXES, MID = ("KXHIGH", "KXLOW", "KXRAIN"), 30
NOW = 1_800_000_000.0
SETTLE_HEADER = "settled_time,ticker,result,yes_count,no_count,cost_c,revenue_c,fee_c,profit_c,outcome"


def world(picks, equity_usd=200.0, buy_time="2026-12-02T10:00:00+00:00", extra_log=(), state=None):
    """picks: [(ticker, no_count, cost_c, profit_c)] settled in this order. Returns the data dir."""
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "engine_log.csv"), "w") as f:
        f.write("time,action,ticker,no_price_c,count,cost_usd,net_return,note\n")
        for t, *_ in picks:
            f.write(f"{buy_time},buy_no,{t},96,6,5.76,4%,x\n")
        for line in extra_log:
            f.write(line + "\n")
    with open(os.path.join(d, "settlements.csv"), "w") as f:
        f.write(SETTLE_HEADER + "\n")
        for i, (t, n, cost, profit) in enumerate(picks):
            f.write(f"2026-12-{3 + i // 1000:02d}T{(i // 60) % 24:02d}:{i % 60:02d}:00Z,{t},no,0,{n},{cost},"
                    f"{cost + profit},0,{profit},{'win' if profit >= 0 else 'loss'}\n")
    with open(os.path.join(d, "equity.csv"), "w") as f:
        f.write(f"2026-12-06T21:00:00+00:00,{equity_usd:.2f},100.00\n")
    if state is not None:
        json.dump(state, open(os.path.join(d, b.STATE_NAME), "w"))
    return d


def tail(i, profit=24, n=6, cost=576):
    return (f"KXHIGHNY-26DEC{i:04d}-T{i}", n, cost, profit)


def run(d, now=NOW):
    return b.run(d, PREFIXES, MID, now)


paused = lambda d: os.path.exists(os.path.join(d, b.PAUSE_NAME))
state = lambda d: json.load(open(os.path.join(d, b.STATE_NAME)))
rules_of = lambda r: [line.split(",")[-1].split(":")[0] for line in r["alert_rows"]]

# healthy: nothing trips, no flag, no state file written
d = world([tail(i) for i in range(10)])
r = run(d)
assert r["alert_rows"] == [] and not paused(d) and "10 tails" in r["summary"], r

# a: one ticker loses more than 6% of equity ($100 -> $6); an earlier win keeps rule b out of it
d = world([tail(0, profit=2000), tail(1, profit=-600)], equity_usd=100)
assert run(d)["alert_rows"] == [] and not paused(d)                       # exactly the limit: no
d = world([tail(0, profit=2000), tail(1, profit=-601)], equity_usd=100)
r = run(d)
assert paused(d) and rules_of(r) == ["rule a"] and ",TAILS_STOP,KXHIGHNY-" in r["alert_rows"][0], r
assert run(d)["alert_rows"] == []                                         # same ticker: not again
with open(os.path.join(d, "settlements.csv"), "a") as f:                   # another big loser: again
    f.write("2026-12-09T00:00:00Z,KXHIGHCHI-26DEC09-T1,no,0,6,576,0,0,-700,loss\n")
open(os.path.join(d, "engine_log.csv"), "a").write("2026-12-08T00:00:00+00:00,buy_no,KXHIGHCHI-26DEC09-T1,96,6,5.76,4%,x\n")
assert rules_of(run(d)) == ["rule a"]

# b: total below -$35 (not at -$35)
d = world([tail(i, profit=-1750) for i in range(2)], equity_usd=1000)
assert run(d)["alert_rows"] == []
d = world([tail(0, profit=-1750), tail(1, profit=-1751)], equity_usd=1000,
          state={"tripped": [{"rule": "c", "ack": True}]})                 # c already used: test b alone
r = run(d)
assert rules_of(r) == ["rule b"] and paused(d), r
assert run(d)["alert_rows"] == []                                         # unacked: never again
s = state(d); s["tripped"][-1]["ack"] = True; json.dump(s, open(os.path.join(d, b.STATE_NAME), "w"))
assert run(d)["alert_rows"] == []                                         # acked but no new loss: no
with open(os.path.join(d, "settlements.csv"), "a") as f:                   # acked + a new loss + still below: again
    f.write("2026-12-09T00:00:00Z,KXHIGHCHI-26DEC09-T2,no,0,6,576,575,0,-1,loss\n")
open(os.path.join(d, "engine_log.csv"), "a").write("2026-12-08T00:00:00+00:00,buy_no,KXHIGHCHI-26DEC09-T2,96,6,5.76,4%,x\n")
assert rules_of(run(d)) == ["rule b"]

# c: 4 losses among the first 50 (a loss at position 51 does not count)
small = lambda i: tail(i, profit=-1)
d = world([small(0), small(1), small(2)] + [tail(i) for i in range(3, 50)] + [small(50)], equity_usd=1000)
assert "rule c" not in rules_of(run(d))
d = world([small(0), small(1), small(2), small(3)] + [tail(i) for i in range(4, 50)], equity_usd=1000)
r = run(d)
assert rules_of(r) == ["rule c"], r
s = state(d); s["tripped"][-1]["ack"] = True; json.dump(s, open(os.path.join(d, b.STATE_NAME), "w"))
assert "rule c" not in rules_of(run(d))                                   # c trips once, ever

# d: 9 losses in the first 100, then in the last 100 (rolling); c already used so d is tested alone
c_used = {"tripped": [{"rule": "c", "ack": True}]}
spaced = lambda k: [small(i) if i % 11 == 10 and i // 11 < k else tail(i) for i in range(100)]
d = world(spaced(8), equity_usd=1000, state=c_used)
assert "rule d" not in rules_of(run(d))
d = world(spaced(8) + [small(100)], equity_usd=1000, state=c_used)         # 9th loss at #101: 9 in the last 100
r = run(d)
assert rules_of(r) == ["rule d"], r
d = world([small(i) for i in range(9)] + [tail(i) for i in range(9, 109)], equity_usd=1000, state=c_used)
                                                                           # losses rolled out of the window
assert "rule d" not in rules_of(run(d))

# only the engine's weather tails count
d = world([("KXHIGHNY-26DEC10-B40.5", 6, 300, -2000)], equity_usd=1000)    # middle bracket: 50c NO
assert run(d)["alert_rows"] == [] and "0 tails" in run(d)["summary"]
d = world([("KXNBAGAME-26DEC10-LAL", 6, 576, -2000)], equity_usd=1000)     # not weather
assert "0 tails" in run(d)["summary"]
d = world([tail(0, profit=-2000)], buy_time="2026-11-30T10:00:00+00:00")  # bought before TAILS_FROM
assert run(d)["alert_rows"] == [] and not paused(d)
d = world([tail(0, profit=-2000)])
open(os.path.join(d, "engine_log.csv"), "w").write("time,action,ticker,no_price_c,count,cost_usd,net_return,note\n")
assert run(d)["alert_rows"] == [] and not paused(d)                       # not bought by the engine

# flag already there (another cause): still records and alerts, flag left as it was
d = world([tail(0, profit=2000), tail(1, profit=-601)], equity_usd=100)
open(os.path.join(d, b.PAUSE_NAME), "w").write("drawdown\n")
assert rules_of(run(d)) == ["rule a"] and open(os.path.join(d, b.PAUSE_NAME)).read() == "drawdown\n"

# no data: never pauses, alerts at most every 12 h
d = world([tail(0, profit=-5000)])
os.remove(os.path.join(d, "settlements.csv"))
r = run(d)
assert not paused(d) and r["alert_rows"][0].split(",")[1] == "TAILS_BRAKE_NODATA", r
assert run(d, NOW + 3600)["alert_rows"] == [] and run(d, NOW + 13 * 3600)["alert_rows"]
d = world([tail(0)])
open(os.path.join(d, "settlements.csv"), "w").write("garbage\n1,2\n")
assert not paused(d) and run(d)["alert_rows"][0].split(",")[1] == "TAILS_BRAKE_NODATA"
d = world([tail(0)])
open(os.path.join(d, "equity.csv"), "w").write("")
assert run(d)["alert_rows"][0].split(",")[1] == "TAILS_BRAKE_NODATA" and not paused(d)
open(os.path.join(d, b.STATE_NAME), "w").write("{broken")                 # broken state: start over, no crash
assert "summary" in run(d, NOW + 99 * 3600)

# AST: the brake never deletes or renames onto the pause flag, and never sets ack to anything but False
tree = ast.parse(open(os.path.join(ROOT, "tails_brake.py")).read())
for n in ast.walk(tree):
    if isinstance(n, ast.Call):
        name = getattr(n.func, "attr", None) or getattr(n.func, "id", None)
        assert name not in ("remove", "unlink", "rmtree", "rmdir", "truncate"), f"line {n.lineno}: {name}"
        if ast.unparse(n.func) in ("os.replace", "os.rename"):
            assert ast.unparse(n.args[1]) == "path", "os.replace only onto the state file"
    if isinstance(n, ast.Dict):
        for k, v in zip(n.keys, n.values):
            if isinstance(k, ast.Constant) and k.value == "ack":
                assert isinstance(v, ast.Constant) and v.value is False, f"line {n.lineno}: ack set"
    if isinstance(n, ast.Assign):
        for t in n.targets:
            assert not (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value == "ack"), f"line {n.lineno}: ack assigned"
    if isinstance(n, ast.keyword) and n.arg == "ack":
        assert isinstance(n.value, ast.Constant) and n.value.value is False
src = open(os.path.join(ROOT, "tails_brake.py")).read()
assert '"w"' in src and src.count("PAUSE_NAME") >= 2

# remote_run: TAILS_STOP and TAILS_BRAKE_NODATA are alerts; the brake runs before the payload is built
os.environ.setdefault("RUN_TOKEN", "test-only"); os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:9")
import remote_run as rr  # noqa: E402
alert = tempfile.mktemp()
rr.ALERT_FILE = alert
rr.write_alerts(["2026-12-07T10:00:00,TAILS_STOP,KXHIGHNY-1,,,,,rule a: x"])
text = open(alert).read()
assert text.startswith(rr.ALERT_ACTIONS["TAILS_STOP"]) and "rule a" in text, text
assert "TAILS_BRAKE_NODATA" in rr.ALERT_ACTIONS
main_src = ast.unparse(next(n for n in ast.parse(open(os.path.join(ROOT, "remote_run.py")).read()).body
                            if isinstance(n, ast.FunctionDef) and n.name == "main"))
assert main_src.index("tails_brake.run(DATA)") < main_src.index("payload = "), "brake must run before the sync payload"
assert b.CUM_LOSS_C == 3500 and b.BIG_LOSS_FRAC == 0.06 and b.TAILS_FROM == rr.JUDGE_FROM
assert (b.FIRST_N, b.FIRST_LOSSES, b.WINDOW_N, b.WINDOW_LOSSES) == (50, 4, 100, 9)   # recalibrated Dec 6

# the sync request fails after a pause was decided: the alert still goes out (ALERT_FILE is written
# before the request; kalshi-sync.sh hands it to the outbox even when remote_run fails), for the
# tails brake and for the 300 pick stop rule (EDGE_STOP)
class _Resp:
    status_code, text, ok = 500, "server error", False


def sync_that_fails(d, stop_after=None):
    for name in ("STATE", "PAUSE", "LOCATION", "LOG", "EQUITY", "ACK"):
        setattr(rr, name, os.path.join(d, os.path.basename(getattr(rr, name))))
    rr.DATA = d
    rr.ALERT_FILE = tempfile.mktemp()
    rr.requests.get = lambda *a, **k: type("R", (), {"ok": True})()
    rr.requests.post = lambda *a, **k: _Resp()
    old = rr.STOP_AFTER_PICKS
    if stop_after:
        rr.STOP_AFTER_PICKS = stop_after
    try:
        rr.main()
        raise AssertionError("the sync should have failed")
    except SystemExit:
        pass
    finally:
        rr.STOP_AFTER_PICKS = old
    return open(rr.ALERT_FILE).read() if os.path.exists(rr.ALERT_FILE) else ""


d = world([tail(0, profit=2000), tail(1, profit=-601)], equity_usd=100)
text = sync_that_fails(d)
assert os.path.exists(os.path.join(d, "PAUSED.flag")), "paused"
assert text.startswith(rr.ALERT_ACTIONS["TAILS_STOP"]) and "rule a" in text, text
assert rules_of(run(d)) == [], "the next sync does not decide again: this alert was the only one"
d = world([tail(0, profit=-100), tail(1, profit=-100)], equity_usd=1000, state={"tripped": [{"rule": "c", "ack": True}]})
text = sync_that_fails(d, stop_after=2)
assert rr.ALERT_ACTIONS["EDGE_STOP"] in text and os.path.exists(os.path.join(d, "PAUSED.flag")), text
print("All tails brake checks passed.")
