"""How often do our real resting orders fill, by what the trade tape showed at our price?
Reads data/order_outcomes.csv (live), writes data/research/fill_calibration.md and .json.
The backtest report uses the 'touched only' fill share for its realistic scenario."""
import csv, json, os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rows = [x for x in csv.DictReader(open(os.path.join(HERE, "order_outcomes.csv"))) if x["count"] not in ("", "0")]


def group(x):
    if float(x["through_trades"] or 0) > 0:
        return "traded through"
    return "touched only" if float(x["touch_trades"] or 0) > 0 else "no trade at our price"


def kind(x):
    t = x["ticker"]
    if t.startswith(("KXHIGH", "KXLOW")):
        return "weather"
    return "sports" if t.split("-")[0].endswith(("GAME", "MATCH")) else "other"


out, lines = {}, ["# Live fill calibration", "",
                  f"{len(rows)} live orders from data/order_outcomes.csv.", "",
                  "| orders | what traded at our price | orders | any fill | full fill | contracts filled |",
                  "|---|---|---|---|---|---|"]
for k in ("all", "weather", "sports", "other"):
    for g in ("traded through", "touched only", "no trade at our price"):
        s = [x for x in rows if group(x) == g and (k == "all" or kind(x) == k)]
        if not s:
            continue
        frac = sum(float(x["filled"] or 0) for x in s) / sum(float(x["count"]) for x in s)
        anyf = sum(float(x["filled"] or 0) > 0 for x in s) / len(s)
        full = sum(float(x["filled"] or 0) >= float(x["count"]) for x in s) / len(s)
        out.setdefault(k, {})[g] = {"orders": len(s), "contracts_filled": round(frac, 3)}
        lines.append(f"| {k} | {g} | {len(s)} | {anyf:.0%} | {full:.0%} | {frac:.0%} |")
os.makedirs(os.path.join(HERE, "research"), exist_ok=True)
open(os.path.join(HERE, "research", "fill_calibration.md"), "w").write("\n".join(lines) + "\n")
json.dump(out, open(os.path.join(HERE, "research", "fill_calibration.json"), "w"), indent=1)
print("\n".join(lines))
