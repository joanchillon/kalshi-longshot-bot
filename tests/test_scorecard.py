import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())
import os, sys, csv, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scorecard
d = tempfile.mkdtemp()
with open(os.path.join(d, "predictions.csv"), "w", newline="") as f:
    w = csv.writer(f); w.writerow(["time", "ticker", "mtype", "kind", "yes_mid", "no_price_c", "frac", "model_yes_pct", "gap"])
    w.writerow(["t", "A", "weather", "weather middle", "60", "39", "0.09", "20", "40"])
    w.writerow(["t", "A", "weather", "weather middle", "61", "38", "0.09", "21", "40"])   # re-post: ignored
    w.writerow(["t", "B", "weather", "weather middle", "50", "49", "0.03", "40", "10"])
    w.writerow(["t", "C", "crypto", "cheap NO band", "75", "24", "0.03", "", ""])
with open(os.path.join(d, "settlements.csv"), "w", newline="") as f:
    w = csv.writer(f); w.writerow(["settled_time", "ticker", "result", "yes_count", "no_count", "cost_c", "revenue_c", "fee_c", "profit_c", "outcome"])
    w.writerow(["t", "A", "no", 0, 10, 390, 1000, 0, 610, "win"])
    w.writerow(["t", "B", "yes", 0, 10, 490, 0, 0, -490, "loss"])
    w.writerow(["t", "C", "no", 0, 10, 240, 1000, 0, 760, "win"])
assert scorecard.run(d) == 3
md = open(os.path.join(d, "scorecard.md")).read()
assert "weather middle | 2 | 50%" in md and "cheap NO band | 1 | 100%" in md and "Model calibration" in md, md
print("scorecard ok")
