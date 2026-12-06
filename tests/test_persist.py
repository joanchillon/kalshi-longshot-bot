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

print(f"All {checks} persistence checks passed.")
