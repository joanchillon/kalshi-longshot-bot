import ast, os, sys
# load merge_state from server.py without starting the server
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")).read()
fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "merge_state")
ns = {}
exec(compile(ast.Module([fn], []), "server.py", "exec"), ns)
merge = ns["merge_state"]
saved = {"peak_equity_c": 24865, "day": "2026-12-02", "day_start_equity_c": 23508, "day_stopped": False,
         "engine_tickers": ["A", "B"], "added_on": ["A"], "fills_ts": 100, "placed_mid": {"A": 3}}
live = {"peak_equity_c": 23400, "day": "2026-12-02", "day_start_equity_c": 23400, "day_stopped": False,
        "engine_tickers": ["C"], "added_on": [], "fills_ts": 200, "placed_mid": {"C": 40}}
m = merge(saved, live)
assert m["peak_equity_c"] == 24865 and m["day_start_equity_c"] == 23508, m
assert m["engine_tickers"] == ["A", "B", "C"] and m["added_on"] == ["A"] and m["fills_ts"] == 200
assert m["placed_mid"] == {"A": 3, "C": 40}
live2 = dict(live, day="2026-12-03")                     # new day since the save: live wins
assert merge(saved, live2)["day_start_equity_c"] == 23400
print("All restart checks passed.")

# restore_from_github: pause flag and saved state come back before trading
import tempfile, types, threading
fn2 = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "restore_from_github")
d = tempfile.mkdtemp()
store = {"st": {"peak_equity_c": 100}}
kbs = types.SimpleNamespace(PAUSE_FLAG=os.path.join(d, "P"), load_state=lambda: store["st"],
                            save_state=lambda s: store.__setitem__("st", s))
class R:
    def __init__(self, code, body=None): self.status_code, self.body = code, body
    def json(self): return self.body
fake = types.ModuleType("requests")
fake.get = lambda url, timeout: R(200) if url.endswith("PAUSED.flag") else R(200, {"peak_equity_c": 24865, "added_on": ["X"]})
sys.modules["requests"] = fake
kbs.StateUnreadable = type("StateUnreadable", (Exception,), {})
fn3 = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "restart_local_state")
ns2 = {"kb": kbs, "REPO": "a/b", "PERSIST": False, "LOCK": threading.Lock(), "merge_state": merge, "os": os}
exec(compile(ast.Module([fn2, fn3], []), "server.py", "exec"), ns2)
assert ns2["restore_from_github"]() is True
assert os.path.exists(kbs.PAUSE_FLAG) and store["st"]["peak_equity_c"] == 24865 and store["st"]["added_on"] == ["X"]
fake.get = lambda url, timeout: R(404)
os.remove(kbs.PAUSE_FLAG)
assert ns2["restore_from_github"]() is False and not os.path.exists(kbs.PAUSE_FLAG)
print("All restore checks passed.")
