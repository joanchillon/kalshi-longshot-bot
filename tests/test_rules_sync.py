"""Automatic rules in the sync (rules_sync.py, K-R1): K-X1, K-D5 and K-F2 just under and just over the
Validator's limits, each fires once, warnings never pause, no data never pauses, the tails brake runs
unchanged inside it, the code never deletes the pause flag or sets ack (AST), and remote_run alerts.
Offline.  Run:  python tests/test_rules_sync.py"""
import ast, json, os, re, shutil, sys, tempfile
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import rules_sync as rs  # noqa: E402
import tails_brake as tb  # noqa: E402

PREFIXES, MID = ("KXHIGH", "KXLOW", "KXRAIN"), 30
SETTLE_HEADER = "settled_time,ticker,result,yes_count,no_count,cost_c,revenue_c,fee_c,profit_c,outcome"
ts = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
NOW = ts("2026-12-07T12:00:00")


def world(buys=(), settles=(), fills=(), positions=(), equity_usd=100.0, equity_rows=None):
    """buys: [(time, ticker, no_price_c)]; settles: [(time, ticker, no_count, cost_c, profit_c)];
    fills: [(time, ticker)]; positions: [ticker]."""
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "engine_log.csv"), "w") as f:
        f.write("time,action,ticker,no_price_c,count,cost_usd,net_return,note\n")
        for t, k, p in buys:
            f.write(f"{t}+00:00,buy_no,{k},{p},6,5.76,4%,filled 0.00 | x\n")
    with open(os.path.join(d, "settlements.csv"), "w") as f:
        f.write(SETTLE_HEADER + "\n")
        for t, k, n, cost, profit in settles:
            f.write(f"{t}Z,{k},no,0,{n},{cost},{cost + profit},0,{profit},{'win' if profit >= 0 else 'loss'}\n")
    with open(os.path.join(d, "picks.csv"), "w") as f:
        f.write("fill_time,ticker,contracts,no_price_c,cost_usd\n")
        for t, k in fills:
            f.write(f"{t}Z,{k},6.0,97,5.82\n")
    with open(os.path.join(d, "equity.csv"), "w") as f:
        for t, usd in equity_rows or [("2026-12-07T11:30:00", equity_usd)]:
            f.write(f"{t}+00:00,{usd:.2f},50.00\n")
    json.dump({"positions": [[p, "-6.00"] for p in positions]}, open(os.path.join(d, "engine_snapshot.json"), "w"))
    return d


def run(d, now=NOW):
    return rs.run(d, PREFIXES, MID, now)


paused = lambda d: os.path.exists(os.path.join(d, rs.PAUSE_NAME))
actions = lambda r: [line.split(",")[1] for line in r["alert_rows"]]
state = lambda d: json.load(open(os.path.join(d, rs.STATE_NAME)))
FRESH = ("2026-12-07T10:00:00", "KXSETTLED-26DEC06-A", 1, 50, 50)      # a recent settlement: K-D5 quiet

# --- the Validator's values, and RULES_FROM = the engine's tails only start
assert (rs.BIG_LOSS_FRAC, rs.KX1_MULT, rs.NO_SETTLE_H, rs.OVERDUE_H, rs.FILL_N) == (0.06, 2, 36, 36, 100)
assert rs.PICK_FRAC_SINCE == (("2026-12-05T19:45", 0.03),)
assert rs.BIG_LOSS_FRAC == tb.BIG_LOSS_FRAC
dd = re.search(r'^DD_PEAK_SINCE = "([^"]+)"', open(os.path.join(ROOT, "engine.py")).read(), re.M).group(1)
assert dd.startswith(rs.RULES_FROM), (dd, rs.RULES_FROM)

# --- healthy: nothing fires, no flag, no state file
d = world(settles=[FRESH])
r = run(d)
assert r["alert_rows"] == [] and not paused(d) and not os.path.exists(os.path.join(d, rs.STATE_NAME)), r

# --- K-X1: limit = 6% of $100 = $6.00, any strategy (here a non weather ticker the brake ignores)
B = "2026-12-06T10:00:00"
d = world(buys=[(B, "KXFOO-26DEC06-X", 40)], settles=[FRESH, ("2026-12-07T09:00:00", "KXFOO-26DEC06-X", 10, 600, -600)])
assert run(d)["alert_rows"] == [] and not paused(d)                       # exactly the limit: no
d = world(buys=[(B, "KXFOO-26DEC06-X", 40)], settles=[FRESH, ("2026-12-07T09:00:00", "KXFOO-26DEC06-X", 10, 601, -601)])
r = run(d)
assert actions(r) == ["RULE_KX1"] and paused(d), r
assert "lost $6.01 (limit $6.00" in r["alert_rows"][0] and r["alert_rows"][0].count(",") == 7, r
s = state(d)
assert s["tripped"][0]["rule"] == "K-X1" and s["tripped"][0]["ack"] is False
assert run(d, NOW + 3600)["alert_rows"] == [], "same ticker: once"
# the limit uses the equity WHEN BOUGHT: $200 then, $100 now -> limit $12.00, not $6.00
EQ = [("2026-12-06T09:00:00", 200.0), ("2026-12-07T11:30:00", 100.0)]
d = world(buys=[(B, "KXFOO-26DEC06-X", 40)], settles=[FRESH, ("2026-12-07T09:00:00", "KXFOO-26DEC06-X", 20, 1200, -1200)],
          equity_rows=EQ)
assert run(d)["alert_rows"] == [] and not paused(d)
d = world(buys=[(B, "KXFOO-26DEC06-X", 40)], settles=[FRESH, ("2026-12-07T09:00:00", "KXFOO-26DEC06-X", 20, 1201, -1201)],
          equity_rows=EQ)
r = run(d)
assert actions(r) == ["RULE_KX1"] and "limit $12.00" in r["alert_rows"][0], r
assert state(d)["tripped"][0]["bought"] == B + "+00:00" and state(d)["tripped"][0]["pick_frac"] == 0.03
# a later change of the pick size (added with its date) never re-judges tickers bought before it
old_sched = rs.PICK_FRAC_SINCE
rs.PICK_FRAC_SINCE = (("2026-12-05T19:45", 0.03), ("2026-12-06T12:00", 0.015))
try:
    d = world(buys=[(B, "KXFOO-1", 40), ("2026-12-06T13:00:00", "KXFOO-2", 40)],
              settles=[FRESH, ("2026-12-07T09:00:00", "KXFOO-1", 10, 500, -500),
                       ("2026-12-07T09:01:00", "KXFOO-2", 10, 301, -301)])
    r = run(d)                                     # FOO-1: $5 < $6 (3%); FOO-2: $3.01 > $3 (1.5%)
    assert [x.split(",")[2] for x in r["alert_rows"]] == ["KXFOO-2"], r
finally:
    rs.PICK_FRAC_SINCE = old_sched
# first bought before RULES_FROM (the Dec 5 middles at 9%): never counted
d = world(buys=[("2026-12-05T19:44:00", "KXHIGHMIA-26DEC04-B84.5", 40)],
          settles=[FRESH, ("2026-12-05T13:07:00", "KXHIGHMIA-26DEC04-B84.5", 30, 1904, -1904)])
assert "K-X1" not in str(run(d)["alert_rows"]) and not paused(d)
# a weather tail the brake's rule a already paused for: reported once (TAILS_STOP), not twice
d = world(buys=[(B, "KXHIGHNY-26DEC06-T1", 96)], settles=[FRESH, ("2026-12-07T09:00:00", "KXHIGHNY-26DEC06-T1", 6, 700, -700)])
r = run(d)
assert actions(r) == ["TAILS_STOP"] and paused(d), r

# --- K-D5: 36 h without settlements AND a market that ended more than 36 h ago -> warn, never pause
LAST = "2026-12-06T00:00:00"
late = "KXHIGHNY-26DEC04-B40"                 # day ends Dec 5 00:00 -> overdue after Dec 6 12:00
d = world(settles=[(LAST, "KXOLD-26DEC03-A", 1, 50, 50)], positions=[late, "KXHIGHNY-26DEC07-B40"])
assert run(d, ts("2026-12-07T11:59:00"))["alert_rows"] == []                 # 35.98 h quiet: no
r = run(d, ts("2026-12-07T12:00:00"))                                        # 36 h: warn
assert actions(r) == ["RULE_KD5"] and late in r["alert_rows"][0] and not paused(d), r
assert run(d, ts("2026-12-07T13:00:00"))["alert_rows"] == [], "at most once every 24 h"
assert actions(run(d, ts("2026-12-08T12:00:00"))) == ["RULE_KD5"]
d = world(settles=[("2026-12-05T17:00:00", "KXOLD-26DEC04-A", 1, 50, 50)], positions=["KXHIGHNY-26DEC06-B40"])
assert run(d, ts("2026-12-08T11:59:00"))["alert_rows"] == []                 # quiet 67 h, Dec 6 market not overdue yet
assert actions(run(d, ts("2026-12-08T12:01:00"))) == ["RULE_KD5"]            # 36 h after its day ended
assert rs.market_day_end("KXFOMCDISSENTCOUNT-26DEC-0") is None and rs.market_day_end("KXX-26FOO01-A") is None

# --- K-F2: none of the last 100 expired tail orders got a fill -> warn, never pause
def orders(n, start=ts("2026-12-06T00:00:00"), price=97):
    out = []
    for i in range(n):
        t = datetime.fromtimestamp(start + i * 600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        out.append((t, f"KXHIGHNY-26DEC07-T{i}", price))
    return out
o50 = orders(100)                                                            # the window (name kept)
d = world(buys=o50, settles=[FRESH])
r = run(d)
assert actions(r) == ["RULE_KF2"] and not paused(d), r
assert run(d, NOW + 3600)["alert_rows"] == [] and actions(run(d, NOW + 24 * 3600)) == ["RULE_KF2"]
assert run(world(buys=o50[1:], settles=[FRESH]))["alert_rows"] == []          # 99 orders: not judged
fill_in = (datetime.fromtimestamp(ts(o50[10][0]) + 34 * 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), o50[10][1])
assert run(world(buys=o50, settles=[FRESH], fills=[fill_in]))["alert_rows"] == []   # one fill: fine
fill_late = (datetime.fromtimestamp(ts(o50[10][0]) + 36 * 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), o50[10][1])
assert actions(run(world(buys=o50, settles=[FRESH], fills=[fill_late]))) == ["RULE_KF2"]   # after expiry: not its fill
assert run(world(buys=orders(100, price=60), settles=[FRESH]))["alert_rows"] == []  # not tails: not counted
young = orders(100, start=NOW - 99 * 600 - 60)                                   # the newest are still live
assert run(world(buys=young, settles=[FRESH]))["alert_rows"] == []
old = orders(100, start=ts("2026-12-04T10:00:00"))                               # before RULES_FROM
assert run(world(buys=old, settles=[FRESH]))["alert_rows"] == []

# --- no data: warn (at most every 12 h), never pause; the brake still runs
d = world(settles=[FRESH])
os.remove(os.path.join(d, "picks.csv"))
r = run(d)
assert actions(r) == ["RULES_NODATA"] and "K-F2" in r["alert_rows"][0] and not paused(d), r
assert run(d, NOW + 3600)["alert_rows"] == [] and actions(run(d, NOW + 12 * 3600)) == ["RULES_NODATA"]
d = world(settles=[FRESH])
os.remove(os.path.join(d, "engine_snapshot.json"))
assert actions(run(d)) == ["RULES_NODATA"] and not paused(d)
open(os.path.join(d, rs.STATE_NAME), "w").write("{broken")                     # broken state: no crash
assert "summary" in run(d, NOW + 99 * 3600)

# --- the tails brake inside rules_sync behaves exactly as on its own (same rows, same state)
def tails_world():
    picks = [(f"KXHIGHNY-26DEC{i:04d}-T{i}", 6, 576, -100 if i % 3 == 0 else 24) for i in range(12)]
    return world(buys=[("2026-12-02T10:00:00", p[0], 96) for p in picks],
                 settles=[(f"2026-12-03T00:{i:02d}:00", *p) for i, p in enumerate(picks)], equity_usd=200)
a, b2 = tails_world(), tails_world()
alone = tb.run(a, PREFIXES, MID, NOW)
inside = run(b2)
assert alone["alert_rows"] == [x for x in inside["alert_rows"] if ",TAILS_" in x], (alone, inside)
assert inside["summary"].startswith(alone["summary"])
sa = open(os.path.join(a, tb.STATE_NAME)).read() if os.path.exists(os.path.join(a, tb.STATE_NAME)) else None
sb = open(os.path.join(b2, tb.STATE_NAME)).read() if os.path.exists(os.path.join(b2, tb.STATE_NAME)) else None
assert sa == sb and paused(a) == paused(b2) and actions(alone) == ["TAILS_STOP"], (sa, sb)

# --- AST: never deletes or renames onto the pause flag, never sets ack to anything but False
tree = ast.parse(open(os.path.join(ROOT, "rules_sync.py")).read())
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

# --- remote_run: the new actions are alerts, and the rules run before the payload is built
os.environ.setdefault("RUN_TOKEN", "test-only"); os.environ.setdefault("ENGINE_URL", "http://127.0.0.1:9")
import remote_run as rr  # noqa: E402
for a_ in ("RULE_KX1", "RULE_KD5", "RULE_KF2", "RULES_NODATA", "TAILS_STOP", "TAILS_BRAKE_NODATA"):
    assert a_ in rr.ALERT_ACTIONS, a_
alert = tempfile.mktemp()
rr.ALERT_FILE = alert
rr.write_alerts(["2026-12-07T10:00:00,RULE_KX1,KXFOO-1,,,,,ticker lost $9.00"])
assert open(alert).read().startswith("### " + rr.ALERT_ACTIONS["RULE_KX1"]) or \
    rr.ALERT_ACTIONS["RULE_KX1"] in open(alert).read()
main_src = ast.unparse(next(n for n in ast.parse(open(os.path.join(ROOT, "remote_run.py")).read()).body
                            if isinstance(n, ast.FunctionDef) and n.name == "main"))
assert main_src.index("rules_sync.run(DATA)") < main_src.index("payload = ")
assert "tails_brake.run(DATA)" not in main_src, "the brake runs once, inside rules_sync"

# --- the state file cannot be written: run() still returns its warning, never raises
_save = rs.save_state
def _broken(path, state):
    raise OSError("disk full")
rs.save_state = _broken
try:
    r = run(world(buys=orders(100), settles=[FRESH]))
finally:
    rs.save_state = _save
assert actions(r) == ["RULE_KF2"] and "rules state not saved" in r["summary"], r

print("All rules sync checks passed.")
