"""DRY_RUN agreement and both startup paths (engine.py main, server.py main)."""
import os, sys, subprocess, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
base = dict(os.environ, ENGINE_DATA_DIR=tempfile.mkdtemp(), K_API_KEY_ID="PASTE", PORT="18787")

def run(code, **env):
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=dict(base, **env),
                          capture_output=True, text=True, timeout=60)

# server: RENDER_DRY_RUN comes from the same DRY_RUN parsing as engine.load_env
r = run("import server, engine as kb; print(server.RENDER_DRY_RUN, kb.DRY_RUN)", DRY_RUN="false", ENGINE_HOST_ID="x1")
assert r.stdout.split() == ["False", "True"], r.stdout + r.stderr       # live setting read; engine held in dry until a sync
r = run("import server; print(server.RENDER_DRY_RUN)", DRY_RUN="true")
assert r.stdout.strip() == "True"

# server startup check: live without a valid host refuses; practice mode or a valid host passes
for env, code in ((dict(DRY_RUN="false", ENGINE_HOST_ID=""), 2), (dict(DRY_RUN="false", ENGINE_HOST_ID="none"), 2),
                  (dict(DRY_RUN="false", ENGINE_HOST_ID="Bad Host"), 2), (dict(DRY_RUN="true", ENGINE_HOST_ID=""), 0),
                  (dict(DRY_RUN="false", ENGINE_HOST_ID="oracle-kapp-main"), 0)):
    r = run("import server; server.startup_check(); print('started')", **env)
    assert r.returncode == code, (env, r.returncode, r.stderr)
# the real entry point: python server.py live without a host exits 2 before serving
r = subprocess.run([sys.executable, "server.py"], cwd=ROOT, env=dict(base, DRY_RUN="false", ENGINE_HOST_ID=""),
                   capture_output=True, text=True, timeout=60)
assert r.returncode == 2 and "refusing to start live" in r.stderr, (r.returncode, r.stderr[-300:])
# ...and in practice mode it starts and keeps serving
p = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=dict(base, DRY_RUN="true", ENGINE_HOST_ID=""),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(4); alive = p.poll() is None; p.kill()
assert alive, "practice mode server should keep running"

# engine.py main: same rule
r = subprocess.run([sys.executable, "engine.py"], cwd=ROOT, env=dict(base, DRY_RUN="false", ENGINE_HOST_ID=""),
                   capture_output=True, text=True, timeout=60)
assert r.returncode == 2 and "refusing to start live" in r.stderr, (r.returncode, r.stderr[-300:])

# a sync can never make the engine live when this machine's own DRY_RUN says practice
code = """
import server, engine as kb
server.STATUS['synced'] = True
server.restore_from_github = lambda: True
for render_dry, payload_dry in ((True, False), (False, True), (True, True), (False, False)):
    server.RENDER_DRY_RUN = render_dry
    try: server.sync({'dry_run': payload_dry, 'state': {}})
    except Exception: pass
    print(render_dry, payload_dry, kb.DRY_RUN)
"""
r = run(code, DRY_RUN="true", ENGINE_HOST_ID="test-host")
rows = [l.split() for l in r.stdout.strip().splitlines() if l.count(" ") == 2]
assert rows == [["True", "False", "True"], ["False", "True", "True"], ["True", "True", "True"], ["False", "False", "False"]], r.stdout + r.stderr[-500:]
print("startup ok")
