import ast, os, sys
# load merge_state from server.py without starting the server
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")).read()
fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "merge_state")
ns = {}
exec(compile(ast.Module([fn], []), "server.py", "exec"), ns)
merge = ns["merge_state"]
saved = {"peak_equity_c": 24865, "day": "2026-12-02", "day_start_equity_c": 23508, "day_stopped": False,
         "bot_tickers": ["A", "B"], "added_on": ["A"], "fills_ts": 100, "placed_mid": {"A": 3}}
live = {"peak_equity_c": 23400, "day": "2026-12-02", "day_start_equity_c": 23400, "day_stopped": False,
        "bot_tickers": ["C"], "added_on": [], "fills_ts": 200, "placed_mid": {"C": 40}}
m = merge(saved, live)
assert m["peak_equity_c"] == 24865 and m["day_start_equity_c"] == 23508, m
assert m["bot_tickers"] == ["A", "B", "C"] and m["added_on"] == ["A"] and m["fills_ts"] == 200
assert m["placed_mid"] == {"A": 3, "C": 40}
live2 = dict(live, day="2026-12-03")                     # new day since the save: live wins
assert merge(saved, live2)["day_start_equity_c"] == 23400
print("All restart checks passed.")
