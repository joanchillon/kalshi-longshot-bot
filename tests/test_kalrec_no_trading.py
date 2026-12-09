"""kalrec phase 1: nothing new sends POST, PUT or DELETE to Kalshi, imports the engine's signed client or any
engine module, or reads the production key or env files. Static check of every new file."""
import ast, glob, os, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sorted(glob.glob(os.path.join(ROOT, "tools", "recorder", "**", "*.py"), recursive=True)
            + glob.glob(os.path.join(ROOT, "tools", "recorder_pull", "*.py")))
OTHER = sorted(glob.glob(os.path.join(ROOT, "deploy", "kalrec", "**", "*"), recursive=True)
               + glob.glob(os.path.join(ROOT, "tools", "recorder_pull", "*.ps1")))
assert len(PY) >= 5, PY
ENGINE_MODULES = {os.path.splitext(f)[0] for f in os.listdir(ROOT) if f.endswith(".py")}
assert {"engine", "server", "endpoints", "risk"} <= ENGINE_MODULES
FORBIDDEN = ENGINE_MODULES | {"cryptography", "requests", "kalshi_python", "tools"}
WRITE = {"POST", "PUT", "DELETE", "PATCH"}

for path in PY:
    src = open(path, encoding="utf-8-sig").read()
    tree = ast.parse(src)
    rel = os.path.relpath(path, ROOT)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in FORBIDDEN, (rel, a.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and (node.module or "").split(".")[0] not in FORBIDDEN, (rel, node.module)
    talks_kalshi = "kalshi.com" in src or "kalshi.co" in src
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = ast.unparse(node.func)
        if talks_kalshi:
            # a Kalshi caller may only build plain GET requests: no data, no method, no requests.post and so on
            assert not any(k.arg in ("data", "method") for k in node.keywords), (rel, ast.unparse(node))
            if fn.endswith("urlopen"):
                assert len(node.args) <= 1, (rel, ast.unparse(node))
            if fn.endswith("Request"):
                assert len(node.args) <= 1, (rel, ast.unparse(node))
        for k in node.keywords:
            if k.arg == "method" and isinstance(k.value, ast.Constant):
                assert not talks_kalshi and k.value.value in WRITE and rel.endswith("watchdog.py"), (rel, k.value.value)
    for verb in WRITE:
        if re.search(rf'["\']{verb}["\']', src):
            assert rel.endswith("watchdog.py") and verb == "POST" and not talks_kalshi, (rel, verb)
    assert not re.search(r"(requests|session|urllib3|httpx|http\.client)\w*\.(post|put|delete|patch|request)\(", src, re.I), rel
    assert "delete_object" not in src and "/etc/kapp" not in src and "kalshi-key" not in src, rel

# the uploader only ever calls put_object (always with if_none_match="*") and head_object (read only, on a 412)
up = open(os.path.join(ROOT, "tools", "recorder", "uploader.py"), encoding="utf-8").read()
calls = re.findall(r"self\.client\.(\w+)\(", up)
assert set(calls) <= {"put_object", "head_object", "get_namespace"}, calls
assert 'if_none_match="*"' in up

for path in OTHER:
    if os.path.isdir(path):
        continue
    src = open(path, encoding="utf-8").read()
    rel = os.path.relpath(path, ROOT)
    assert "/etc/kapp" not in src and "kalshi-key" not in src and "K_API_KEY" not in src, rel
    assert not re.search(r"curl[^\n]*-X\s*(POST|PUT|DELETE)", src), rel
    assert not re.search(r"ocid1\.[a-z]+\.oc1\.[a-z0-9-]*\.[a-z0-9]{20,}", src), rel     # no full OCIDs
    assert not re.search(r"hc-ping\.com/[0-9a-f-]{20,}", src), rel                       # no ping URL
    assert not re.search(r"/p/[A-Za-z0-9_+-]{20,}/n/", src), rel                         # no PAR
print(f"ok: {len(PY)} python files and {len([p for p in OTHER if os.path.isfile(p)])} other files: no Kalshi writes, no engine imports, no secrets")
