"""Clean bt-v2: do stop losses help weather tails, middles, politics tails? Hold vs selling NO when YES
bid first reaches L (sell at 100 - YES ask, taker fee 7%*p*(1-p) per contract). Realistic fills."""
import math, os, sys
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "data", "analysis"))
import report, mos_gap as M
def roi(rows, lvl):
    st = pl = 0.0; n = 0
    for x in rows:
        w = report.weight(x, "realistic")
        if w <= 0: continue
        cost = (float(x["no_price"]) + float(x["fee"] or 0)) / 100
        s = x.get(f"stop{lvl}", "") if lvl else ""
        if s not in ("", None):
            p = float(s) / 100
            back = p - math.ceil(7 * p * (1 - p) * 100 - 1e-9) / 10000 * 100 / 100
            back = p - math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100
        else:
            back = 1.0 if x["result"] == "no" else 0.0
        st += w; pl += w * (back - cost) / cost; n += 1
    return f"{pl / st:+.1%} ({n})" if st else "none"
P = {"first half": M.periods["first half"], "second half": M.periods["second half"], "year before": M.periods["year before"]}
groups = {"weather tails": lambda x: x["type"] == "weather" and float(x["yes_mid"]) < 30,
          "weather middles": lambda x: x["type"] == "weather" and float(x["yes_mid"]) >= 30,
          "politics tails": lambda x: x["type"] == "politics" and float(x["yes_mid"]) <= 20}
lines = ["# Stop loss test (clean bt-v2, realistic fills, sell fee included)", ""]
for g, f in groups.items():
    lines += [f"### {g}", "", "| exit | first half | second half | year before |", "|---|---|---|---|"]
    for lvl in (0, 15, 20, 25, 30, 40, 50, 60):
        lines.append(f"| {'hold' if not lvl else f'sell when YES bid hits {lvl}c'} | " +
                     " | ".join(roi([x for x in P[p] if f(x)], lvl) for p in P) + " |")
    lines.append("")
open(os.path.join(HERE, "data", "research", "exits_test.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
