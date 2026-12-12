"""Production lease: always on, only the named host may create orders, cancels always go out,
and a live engine without a valid host name refuses to start. Every order route is checked."""
import os, sys, json, ast, tempfile, subprocess
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tests"))
import engine as kb
kb.risk.ENFORCE = False   # calls order paths outside a scan to test something else; the gate itself: test_risk*.py
from lease_for_tests import grant

d = tempfile.mkdtemp(); lease = os.path.join(d, "lease.json")
def setup(owner=None, host="oracle-kapp-main", broken=False):
    kb.HOST_ID, kb.LEASE_FILE = host, lease
    kb._lease.update(t=0, ok=False)
    if broken:
        open(lease, "w").write("{not json")
    elif owner is None:
        os.path.exists(lease) and os.remove(lease)
    else:
        json.dump({"owner": owner}, open(lease, "w"))

# 1. lease decisions
setup("oracle-kapp-main"); assert kb.lease_ok()
setup("render"); assert not kb.lease_ok()                         # other owner
setup("none"); assert not kb.lease_ok()                           # nobody (cutover step C1)
setup(None); assert not kb.lease_ok()                             # missing lease
setup(broken=True); assert not kb.lease_ok()                      # unreadable lease
setup("", host=""); assert not kb.lease_ok()                      # host name missing
setup("none", host="none"); assert not kb.lease_ok()              # "none" is never a valid host
setup("Bad Host!", host="Bad Host!"); assert not kb.lease_ok()    # invalid host name
# cache: a change is seen after LEASE_CACHE_S, at once with force
setup("oracle-kapp-main"); assert kb.lease_ok()
json.dump({"owner": "render"}, open(lease, "w")); assert kb.lease_ok() and not kb.lease_ok(force=True)

# 2. the one order function refuses before any network call
class Fake:
    def __init__(self): self.calls = []
    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path)); return {"fill_count": "1"}
setup("render"); f = Fake()
try:
    kb.submit_order(f, {"ticker": "X"}); raise SystemExit("order sent without lease")
except RuntimeError as e:
    assert "lease" in str(e)
assert not f.calls
setup("oracle-kapp-main"); kb.submit_order(f, {"ticker": "X"}); assert f.calls == [("POST", "/portfolio/events/orders")]

# 3. the real client also blocks order POST/PUT (defence in depth); cancels (DELETE) and reads go out
class S:
    calls = []
    def request(self, method, url, **k):
        S.calls.append(method)
        class R: status_code = 200; text = "{}"
        R.json = lambda self=None: {}
        return R()
k = kb.Kapp.__new__(kb.Kapp); k.s = S(); k._headers = lambda m, p: {}
setup("render")
for method, path in (("POST", "/portfolio/events/orders"), ("POST", "/portfolio/orders"),
                     ("POST", "/portfolio/events/orders/abc/amend"), ("PUT", "/portfolio/orders/abc")):
    try:
        k.req(method, path, body={}); raise SystemExit(f"{method} {path} went out without lease")
    except RuntimeError:
        pass
assert not S.calls
k.req("DELETE", "/portfolio/events/orders/abc"); k.req("GET", "/portfolio/balance")
assert S.calls == ["DELETE", "GET"]

# 4. every order route: no POST to the order endpoint anywhere except inside submit_order
# Files allowed to POST because they never talk to Kalshi, each checked below so the exemption can't hide an order:
NOT_KALSHI = {
    "tools/deadman_check.py",   # K2 dead man check: only talks to api.github.com (issues and comments)
}
KALSHI_CLIENT = {"engine", "endpoints", "server", "remote_run", "livewatch", "edges", "rules", "health",
                 "selfcheck", "requests", "kalshi_python", "cryptography"}   # anything that could reach Kalshi
for rel in NOT_KALSHI:
    src = open(os.path.join(ROOT, rel)).read()
    imported = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            imported |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            imported.add((n.module or "").split(".")[0] or ".")
    assert not imported & KALSHI_CLIENT and "." not in imported, (rel, imported & KALSHI_CLIENT)
    assert imported <= {"argparse", "json", "os", "sys", "urllib", "datetime"}, (rel, imported)
    assert 'API = "https://api.github.com"' in src and "kalshi.com" not in src and "elections" not in src, rel
offenders, users = [], set()
for dirpath, _, files in os.walk(ROOT):
    if any(p in dirpath for p in ("/tests", "/data", "/.git")):
        continue
    for fn in files:
        if not fn.endswith(".py") or os.path.relpath(os.path.join(dirpath, fn), ROOT).replace(os.sep, "/") in NOT_KALSHI:
            continue
        tree = ast.parse(open(os.path.join(dirpath, fn), encoding="utf-8-sig").read())   # utf-8-sig: tools/recorder/external keeps a BOM
        for fnode in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for c in ast.walk(fnode):
                if isinstance(c, ast.Call):
                    if getattr(c.func, "id", "") == "submit_order" or getattr(c.func, "attr", "") == "submit_order":
                        users.add(fnode.name)
                    args = [a.value for a in c.args if isinstance(a, ast.Constant)]
                    if args and args[0] in ("POST", "PUT") and fnode.name not in ("submit_order", "req"):
                        offenders.append(f"{fn}:{fnode.name}:{c.lineno} {args}")
assert not offenders, offenders
assert {"add_on_spikes", "stop_loss", "_scan"} <= users, users          # add-ons, stop losses, new picks (run_once -> _scan, K18)

# 4b. K7: inside submit_order the lease is checked first, then the risk gate, and only then the POST;
#     the gate really consults risk.reasons and can raise RiskBlocked; risk.py itself sends nothing
eng = ast.parse(open(os.path.join(ROOT, "engine.py")).read())
fns = {n.name: n for n in eng.body if isinstance(n, ast.FunctionDef)}
def calls_in_order(fn):
    out = []
    for c in sorted((c for c in ast.walk(fn) if isinstance(c, ast.Call)), key=lambda c: (c.lineno, c.col_offset)):
        out.append(getattr(c.func, "id", None) or getattr(c.func, "attr", None))
    return out
seq = calls_in_order(fns["submit_order"])
assert "lease_ok" in seq and "risk_gate" in seq and "req" in seq, seq
assert seq.index("lease_ok") < seq.index("risk_gate") < seq.index("req"), seq
gate = calls_in_order(fns["risk_gate"])
assert "reasons" in gate and "RiskBlocked" in gate, gate
risk_src = open(os.path.join(ROOT, "risk.py")).read()
risk_imports = {a.name for n in ast.walk(ast.parse(risk_src)) if isinstance(n, ast.Import) for a in n.names}
risk_imports |= {n.module for n in ast.walk(ast.parse(risk_src)) if isinstance(n, ast.ImportFrom)}
assert risk_imports <= {"math", "time", "micro"}, risk_imports   # pure: no network, no engine, no exchange client
micro_src = open(os.path.join(ROOT, "micro.py")).read()           # K-MICRO: only the ledger file, no network
micro_imports = {a.name for n in ast.walk(ast.parse(micro_src)) if isinstance(n, ast.Import) for a in n.names}
micro_imports |= {n.module for n in ast.walk(ast.parse(micro_src)) if isinstance(n, ast.ImportFrom)}
assert micro_imports <= {"json", "os", "time"}, micro_imports

# 5. route behaviour without the lease: add-ons and stop losses send nothing and log the refusal
kb.DRY_RUN = False
logged = []; kb.log = lambda row: logged.append(row)
class K(Fake):
    def paged(self, path, key, params):
        if "positions" in path:
            return [{"ticker": "KXHIGHNY-26DEC02-B60.5", "position_fp": "-10", "position": -10,
                     "market_exposure_dollars": "9.60"}]
        return []
    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        return {"market": {"yes_bid_dollars": "0.9000", "yes_ask_dollars": "0.9100"}}
setup("render")
k1 = K(); st = {"engine_tickers": ["KXHIGHNY-26DEC02-B60.5"]}
kb.add_on_spikes(k1, st, k1.paged("/portfolio/positions", "", {}), [], 20000, 25000)
assert not [c for c in k1.calls if c[0] == "POST"] and any("lease" in str(r[-1]) for r in logged), logged
old = kb.STOP_LOSS_YES_C; kb.STOP_LOSS_YES_C = 50; kb.save_state(st); logged.clear()
k2 = K(); kb.stop_loss(k2)
assert not [c for c in k2.calls if c[0] == "POST"] and any("lease" in str(r[-1]) for r in logged), logged
setup("oracle-kapp-main"); k3 = K(); kb.stop_loss(k3)
assert [c for c in k3.calls if c[0] == "POST"]                         # with the lease the stop loss goes out
kb.STOP_LOSS_YES_C = old

# 6. a live engine without a valid host refuses to start; practice mode starts
env = dict(os.environ, DRY_RUN="false", ENGINE_HOST_ID="", K_API_KEY_ID="PASTE")
r = subprocess.run([sys.executable, "-c", "import engine as kb; kb.load_env(); kb.check_live_config()"],
                   cwd=ROOT, env=env, capture_output=True, text=True)
assert r.returncode == 2 and "refusing to start live" in r.stderr, (r.returncode, r.stderr)
env.update(DRY_RUN="true")
r = subprocess.run([sys.executable, "-c", "import engine as kb; kb.load_env(); kb.check_live_config(); print('ok')"],
                   cwd=ROOT, env=env, capture_output=True, text=True)
assert r.returncode == 0 and "ok" in r.stdout
env.update(DRY_RUN="false", ENGINE_HOST_ID="oracle-kapp-main")
r = subprocess.run([sys.executable, "-c", "import engine as kb; kb.load_env(); kb.check_live_config(); print('ok')"],
                   cwd=ROOT, env=env, capture_output=True, text=True)
assert r.returncode == 0
print("lease ok")
