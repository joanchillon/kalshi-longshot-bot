"""ENGINE_PERSIST=1 (Oracle): rows, the unconfirmed batch and the flags survive a restart, and the
saved state comes from the machine's own repo copy (works with a private repo). Off by default."""
import json, os, subprocess, sys, tempfile, textwrap
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(code, **env):
    e = {k: v for k, v in os.environ.items() if k != "ENGINE_PERSIST"}
    e.update(env)
    pre = f"import sys; sys.path.insert(0, {ROOT!r})\n"
    return subprocess.run([sys.executable, "-c", pre + textwrap.dedent(code)], env=e,
                          capture_output=True, text=True, cwd=ROOT)


checks = 0
def ok(cond, msg):
    global checks
    assert cond, msg
    checks += 1


# 1. default: a fresh temp folder, never ENGINE_DATA_DIR (Render behaviour unchanged)
d = tempfile.mkdtemp()
r = run("import server, engine as kb; print(server.TMP); print(server.PERSIST)", ENGINE_DATA_DIR=d)
ok(r.returncode == 0, r.stderr)
tmp, persist = r.stdout.split()
ok(tmp != d and persist == "False", r.stdout)

# 2. refuses a relative folder or the repo's own data/ folder
for bad in ("data", os.path.join(ROOT, "data"), ""):
    r = run("import server", ENGINE_DATA_DIR=bad, ENGINE_PERSIST="1")
    ok(r.returncode == 2 and "refusing to start" in r.stderr, (bad, r.returncode, r.stderr[-200:]))

# 3. persistent: files live in ENGINE_DATA_DIR
r = run("import server, engine as kb; print(server.TMP, kb.LOG_FILE, kb.STATE_FILE)",
        ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
t, log, state = r.stdout.split()
ok(t == d and log.startswith(d) and state.startswith(d), r.stdout)

# 4. a row written before a restart is handed over after it
SYNC = """
import server, engine as kb, json
server.STATUS["state_restored"] = True
server.snapshot = lambda st: {{}}
{body}
"""
r = run(SYNC.format(body='open(kb.LOG_FILE, "w").write("h\\nrow_before_restart\\n")'),
        ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
r = run(SYNC.format(body='a = server.sync({}); print(json.dumps(a["log_rows"])); print(a["batch_id"])'),
        ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
rows, batch = r.stdout.strip().splitlines()[-2:]
ok(json.loads(rows) == ["row_before_restart"], rows)
ok(os.path.exists(os.path.join(d, "pending_batch.json")), "pending batch saved")

# 5. restart before the repo confirmed the batch: it is sent again, then freed by the ack
r = run(SYNC.format(body='open(kb.LOG_FILE, "w").write("h\\nrow_after\\n")\n'
                         'b = server.sync({"ack": "not-it"}); print(json.dumps(b["log_rows"])); print(b["resent"]); print(b["batch_id"])'),
        ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
rows, resent, batch2 = r.stdout.strip().splitlines()[-3:]
ok(json.loads(rows) == ["row_before_restart", "row_after"] and resent == "True", r.stdout)
r = run(SYNC.format(body=f'c = server.sync({{"ack": "{batch2}"}}); print(json.dumps(c["log_rows"])); print(c["resent"])'),
        ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
rows, resent = r.stdout.strip().splitlines()[-2:]
ok(json.loads(rows) == [] and resent == "False", r.stdout)

# 6. restore from the local repo copy: state merged, pause and location flags restored
repo = tempfile.mkdtemp()
json.dump({"peak_equity_c": 24865, "engine_tickers": ["X"]}, open(os.path.join(repo, "state.json"), "w"))
open(os.path.join(repo, "PAUSED.flag"), "w").write("paused")
open(os.path.join(repo, "LOCATION_BLOCKED.flag"), "w").write("x")
d2 = tempfile.mkdtemp()
r = run(f"""
import server, engine as kb, os
server.REPO_DATA = {repo!r}
kb.save_state({{"peak_equity_c": 100, "engine_tickers": ["Y"]}})
print(server.restore_from_github())
st = kb.load_state()
print(st["peak_equity_c"], ",".join(st["engine_tickers"]))
print(os.path.exists(kb.PAUSE_FLAG), os.path.exists(kb.LOCATION_FLAG), kb.location_blocked())
""", ENGINE_DATA_DIR=d2, ENGINE_PERSIST="1")
ok(r.returncode == 0, r.stderr)
lines = r.stdout.strip().splitlines()
ok(lines[-3] == "True" and lines[-2] == "24865 X,Y" and lines[-1] == "True True True", r.stdout)

# 7. no saved state in the repo copy: not restored, so no self start (waits for a sync)
empty = tempfile.mkdtemp()
r = run(f"import server; server.REPO_DATA = {empty!r}; print(server.restore_from_github())",
        ENGINE_DATA_DIR=tempfile.mkdtemp(), ENGINE_PERSIST="1")
ok(r.returncode == 0 and r.stdout.strip().endswith("False"), r.stdout + r.stderr)

# 8. state is written atomically (no temp file left behind)
r = run("import engine as kb, os; kb.save_state({'a': 1}); print(kb.load_state()['a'], os.path.exists(kb.STATE_FILE + '.tmp'))",
        ENGINE_DATA_DIR=d2, ENGINE_PERSIST="1")
ok(r.returncode == 0 and r.stdout.split()[-2:] == ["1", "False"], r.stdout + r.stderr)

# 9. path check: nothing inside the repo checkout, its data/ folder or below, symlinks followed
for bad in (os.path.join(ROOT, "data", "engine"), os.path.join(ROOT, "data", "a", "b"), ROOT,
            os.path.join(ROOT, "tmp_engine"), os.path.join(ROOT, "data", "..", "data", "x")):
    r = run("import server", ENGINE_DATA_DIR=bad, ENGINE_PERSIST="1")
    ok(r.returncode == 2 and "refusing to start" in r.stderr, (bad, r.returncode))
link = os.path.join(tempfile.mkdtemp(), "looks_outside")
os.symlink(os.path.join(ROOT, "data"), link)
r = run("import server", ENGINE_DATA_DIR=link, ENGINE_PERSIST="1")
ok(r.returncode == 2 and "refusing to start" in r.stderr, "symlink into data/ refused")
for left in (os.path.join(ROOT, "data", "a", "b"), os.path.join(ROOT, "data", "a"),
             os.path.join(ROOT, "data", "engine"), os.path.join(ROOT, "tmp_engine")):
    if os.path.isdir(left):        # engine.py creates its folder on import, before the refusal: empty
        os.rmdir(left)


# ---- flags. Each engine() call is a separate process, so there is a restart in between.
HEAD = """
import server, engine as kb, os, json
server.REPO_DATA = @@REPO@@
server.STATUS["state_restored"] = True
server.snapshot = lambda st: {}
def flags(): return [os.path.exists(kb.PAUSE_FLAG), os.path.exists(kb.LOCATION_FLAG)]
def out(x): print("OUT " + json.dumps(x))
"""


def engine(d, repo, code):
    r = run(HEAD.replace("@@REPO@@", repr(repo)) + textwrap.dedent(code), ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
    assert r.returncode == 0, r.stderr
    return [json.loads(x[4:]) for x in r.stdout.splitlines() if x.startswith("OUT ")]


def repo_copy(ack="", pause=False, location=False):
    rd = tempfile.mkdtemp()
    json.dump({"peak_equity_c": 1}, open(os.path.join(rd, "state.json"), "w"))
    open(os.path.join(rd, "sync_ack.txt"), "w").write(ack)
    if pause:
        open(os.path.join(rd, "PAUSED.flag"), "w").write("paused")
    if location:
        open(os.path.join(rd, "LOCATION_BLOCKED.flag"), "w").write("x")
    return rd


# 10. a pause the repo had, deleted there while the engine was down: cleared at the restart
d = tempfile.mkdtemp()
o = engine(d, repo_copy(), 'a = server.sync({"paused": True}); out([a["paused"], a["batch_id"]])')
ok(o[0][0] is True, o)
o = engine(d, repo_copy(ack=o[0][1]), 'out(server.restore_from_github()); out(flags())')
ok(o == [True, [False, False]], ("remote clear at restart", o))

# 11. same while running: cleared at the very next sync, no extra interval
d = tempfile.mkdtemp()
o = engine(d, repo_copy(), """
a = server.sync({"paused": True, "location_blocked": True})
b = server.sync({"paused": False, "location_blocked": False, "ack": a["batch_id"]})
out([a["paused"], a["location_blocked"], b["paused"], b["location_blocked"]]); out(flags())""")
ok(o == [[True, True, False, False], [False, False]], ("remote clear next sync", o))

# 12. a pause and a location block found here after the last sync survive the restart and the first
# sync (the repo has not seen them), are reported, and only a later deletion in the repo clears them
d = tempfile.mkdtemp()
o = engine(d, repo_copy(), """
a = server.sync({}); out(a["batch_id"])
open(kb.PAUSE_FLAG, "w").write("paused"); kb.set_location_block("test")""")
b1 = o[0]
o = engine(d, repo_copy(ack=b1), f"""
out(server.restore_from_github()); out(flags())
b = server.sync({{"ack": {b1!r}}}); out([b["paused"], b["location_blocked"], b["batch_id"]])""")
ok(o[1] == [True, True] and o[2][:2] == [True, True], ("new local flags kept", o))
b2 = o[2][2]
o = engine(d, repo_copy(ack=b2, pause=True, location=True), f"""
c = server.sync({{"ack": {b2!r}, "paused": True, "location_blocked": True}})
e = server.sync({{"ack": c["batch_id"]}})
out([c["paused"], c["location_blocked"], e["paused"], e["location_blocked"]])""")
ok(o[0] == [True, True, False, False], ("reported, then cleared by the repo", o))

# 13. the repo never confirmed the batch that carried a new flag (its sync failed): kept and resent
d = tempfile.mkdtemp()
o = engine(d, repo_copy(), """
open(kb.PAUSE_FLAG, "w").write("paused"); kb.set_location_block("test")
a = server.sync({}); b = server.sync({"ack": "an-older-batch"}); c = server.sync({"ack": "an-older-batch"})
out([a["paused"], b["paused"], c["paused"], b["location_blocked"], c["location_blocked"]])""")
ok(o[0] == [True] * 5, ("unconfirmed flags never cleared", o))

# 14. confirmed pause, then a fresh pause written here before the repo's deletion arrives: kept
d = tempfile.mkdtemp()
o = engine(d, repo_copy(), """
import time
a = server.sync({"paused": True})
time.sleep(0.05); os.remove(kb.PAUSE_FLAG); open(kb.PAUSE_FLAG, "w").write("paused again")
b = server.sync({"ack": a["batch_id"]}); out([b["paused"]])""")
ok(o[0] == [True], ("rewritten flag counts as new", o))

# 15. a flag in the repo copy comes back at a restart even if the local folder lost it
o = engine(tempfile.mkdtemp(), repo_copy(pause=True, location=True), 'server.restore_from_github(); out(flags())')
ok(o[0] == [True, True], o)


# ---- pending batch across simulated crashes
def crash_test(when):
    d = tempfile.mkdtemp()
    b1 = engine(d, repo_copy(), 'open(kb.LOG_FILE, "w").write("h\\nr1\\n"); out(server.sync({})["batch_id"])')[0]
    code = HEAD.replace("@@REPO@@", repr(repo_copy())) + textwrap.dedent(f"""
    open(kb.LOG_FILE, "w").write("h\\nr2\\n")
    real = server.save_pending
    def boom():
        if {when!r} == "after_save":
            real()
        os._exit(3)                        # killed: files not deleted, no answer to the sync
    server.save_pending = boom
    server.sync({{"ack": {b1!r}}})""")
    r = run(code, ENGINE_DATA_DIR=d, ENGINE_PERSIST="1")
    ok(r.returncode == 3, ("crash simulated", when, r.returncode, r.stderr[-300:]))
    # restart: the repo only acknowledged b1 (the crashed batch never reached it)
    rows, resent, bx = engine(d, repo_copy(ack=b1), f"""
x = server.sync({{"ack": {b1!r}}}); out([x["log_rows"], x["resent"], x["batch_id"]])""")[0]
    o = engine(d, repo_copy(ack=bx), f"""
open(kb.LOG_FILE, "w").write("h\\nr3\\n")
y = server.sync({{"ack": {bx!r}}}); out([y["log_rows"], y["resent"]])""")
    ok(o[0] == [["r3"], False], (when, "acked batch freed", o))
    return rows, resent


rows, resent = crash_test("before_save")
ok(rows == ["r2"] and resent is False, ("crash before saving the batch: r2 still on disk, sent once", rows, resent))
rows, resent = crash_test("after_save")
ok(resent is True and "r2" in rows and "r1" not in rows,
   ("crash after saving the batch: resent, marked so the repo drops repeats", rows, resent))

# 16. acknowledged before the restart: nothing resent
d = tempfile.mkdtemp()
b1 = engine(d, repo_copy(), 'open(kb.LOG_FILE, "w").write("h\\nr1\\n"); out(server.sync({})["batch_id"])')[0]
o = engine(d, repo_copy(ack=b1), f'x = server.sync({{"ack": {b1!r}}}); out([x["log_rows"], x["resent"]])')
ok(o[0] == [[], False], ("acked batch not resent after restart", o))

# 17. damaged pending or flag files are ignored (no crash, nothing invented)
d = tempfile.mkdtemp()
open(os.path.join(d, "pending_batch.json"), "w").write("{half")
open(os.path.join(d, "flag_sync.json"), "w").write("not json")
o = engine(d, repo_copy(), 'x = server.sync({}); out([x["resent"], x["paused"], x["location_blocked"]])')
ok(o[0] == [False, False, False], o)

# 18. malformed recovery files: never crash startup or a sync, never invent an ack, never clear a flag
BAD_PENDING = [None, [], "text", 5, True, {}, {"id": ""}, {"id": 5, "log_rows": [], "equity_rows": [], "extra": {}},
               {"id": "x"}, {"id": "x", "log_rows": "r", "equity_rows": [], "extra": {}},
               {"id": "x", "log_rows": [1], "equity_rows": [], "extra": {}},
               {"id": "x", "log_rows": [], "equity_rows": None, "extra": {}},
               {"id": "x", "log_rows": [], "equity_rows": [], "extra": []},
               {"id": "x", "log_rows": [], "equity_rows": [], "extra": {"fill_rows": "r"}},
               {"id": "x", "log_rows": [], "equity_rows": [], "extra": {"fill_rows": [1, 2]}},
               {"id": ["x"], "log_rows": [], "equity_rows": [], "extra": {}}]
for bad in BAD_PENDING:
    d = tempfile.mkdtemp()
    json.dump(bad, open(os.path.join(d, "pending_batch.json"), "w"))
    o = engine(d, repo_copy(), """
open(kb.LOG_FILE, "w").write("h\\nnow\\n")
x = server.sync({"ack": "x"}); out([x["log_rows"], x["resent"]])""")
    ok(o[0] == [["now"], False], ("bad pending ignored", bad, o))

# a well formed saved batch still loads and is resent
d = tempfile.mkdtemp()
json.dump({"id": "b0", "log_rows": ["old"], "equity_rows": [], "extra": {"fill_rows": [{"a": "1"}]}},
          open(os.path.join(d, "pending_batch.json"), "w"))
o = engine(d, repo_copy(), 'x = server.sync({"ack": "other"}); out([x["log_rows"], x["resent"], x["fill_rows"]])')
ok(o[0] == [["old"], True, [{"a": "1"}]], ("good pending resent", o))

BAD_FLAGS = [None, [], "text", 7, {"pause": None, "location": []},
             {"pause": {"confirmed": "yes"}, "location": {"confirmed": 1}},
             {"pause": {"sent_in": 5, "sent_mtime": 1, "confirmed": True},
              "location": {"sent_in": "b", "sent_mtime": "1", "confirmed": True}},
             {"pause": {"confirmed": True}, "location": {"sent_in": "b", "confirmed": True}},
             {"pause": {"sent_in": "", "sent_mtime": None, "confirmed": True},
              "location": {"sent_in": "b", "sent_mtime": True, "confirmed": True}}]
for bad in BAD_FLAGS:
    d = tempfile.mkdtemp()
    open(os.path.join(d, "PAUSED.flag"), "w").write("paused")
    open(os.path.join(d, "LOCATION_BLOCKED.flag"), "w").write("blocked")
    json.dump(bad, open(os.path.join(d, "flag_sync.json"), "w"))
    o = engine(d, repo_copy(ack="b"), """
out(server.restore_from_github()); out(flags())
x = server.sync({"ack": "b"}); out([x["paused"], x["location_blocked"]]); out(flags())""")
    ok(o == [True, [True, True], [True, True], [True, True]], ("bad flag record never clears a flag", bad, o))

# a state.json with the wrong root type: restore refuses it (no self start), sync still works.
# K1 (R4): the bad local file is never read as empty nor written over; the sync hands back the
# repo's own state (here peak 1) and reports the error.
for bad in ([], None, "x", 3):
    rd = repo_copy()
    json.dump(bad, open(os.path.join(rd, "state.json"), "w"))
    d = tempfile.mkdtemp()
    json.dump(bad, open(os.path.join(d, "state.json"), "w"))
    o = engine(d, rd, 'out(server.restore_from_github()); x = server.sync({"state": {"peak_equity_c": 1}}); '
                      'out(x["state"].get("peak_equity_c")); out(x["error"])')
    ok(o[0] is False and o[1] == 1 and "cannot be read" in o[2], ("bad state.json", bad, o))
    ok(json.load(open(os.path.join(d, "state.json"))) == bad, ("bad state.json written over", bad))

print(f"All {checks} persistence checks passed.")
