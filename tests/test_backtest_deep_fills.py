import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys
os.environ["BT_FILL_DEEP"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backtest as bt

# research-only fill columns: deeper offsets and queue-aware fills (no network, fake tape)
t0 = 1_000_000
rows = [[t0 + 3600, 4, 100, 1], [t0 + 7200, 4, 2000, 1], [t0 + 10800, 5, 5, 1],
        [t0 + 14400, 4, 5000, 0], [t0 + 20000, 9, 1, 1]]
bt.tape = lambda tk, a, b: rows
o = bt.trade_fills("X", t0, t0 + 86400, 96, 3)          # NO at 96c = YES ask 4c
assert o["f0_touch"] == 1.0 and o["f0_through"] == 3.0
assert o["f0_q250"] == 2.0                                # 2,100 bought at 4c beats a 250 queue
assert o["f0_q1000"] == 2.0 and o["f0_q3000"] == 3.0      # 3,000 queue only clears on the sweep
assert o["f4_through"] == 5.56                            # NO 92c: YES paid 9c > 8c
assert o["f5_through"] == "" and o["f5_q3000"] == ""      # NO 91c: 9c only touched, 1 contract
for f in ("f3_through", "f5_q250"):
    assert f in bt.FIELDS
print("All deep fill checks passed.")
