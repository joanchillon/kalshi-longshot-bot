"""How good are the engine's own estimates? Joins data/predictions.csv (every order, with the
market price and, for weather, the engine's model chance) with settled results and writes
data/scorecard.md: per kind of pick, win rate vs what the price implied, profit per $1,
Brier score of the market price vs the model (lower is better) and model calibration.
Runs every sync (remote_run.py); cheap."""
import csv, os, collections


def _rows(path):
    try:
        return list(csv.DictReader(open(path)))
    except OSError:
        return []


def run(data_dir):
    preds = _rows(os.path.join(data_dir, "predictions.csv"))
    settled = {r["ticker"]: r for r in _rows(os.path.join(data_dir, "settlements.csv"))}
    first = {}
    for p in preds:                       # an order can be re-posted: keep the first estimate
        first.setdefault(p["ticker"], p)
    done = [(p, settled[t]) for t, p in first.items() if t in settled and settled[t].get("result") in ("yes", "no")]
    out = ["# Scorecard: the engine's estimates vs results", "",
           f"{len(first)} markets pick since logging began, {len(done)} settled.", ""]
    if done:
        out += ["| Kind | Settled | NO won | Price said NO wins | Profit per $1 | Brier market | Brier model |",
                "|---|---|---|---|---|---|---|"]
        g = collections.defaultdict(list)
        for p, s in done:
            g[p["kind"]].append((p, s))
        for kind, xs in sorted(g.items()):
            n = len(xs); won = sum(s["result"] == "no" for _, s in xs)
            implied = sum(100 - float(p["yes_mid"]) for p, _ in xs) / n
            cost = sum(float(s.get("cost_c") or 0) for _, s in xs); prof = sum(float(s.get("profit_c") or 0) for _, s in xs)
            bm = sum((float(p["yes_mid"]) / 100 - (s["result"] == "yes")) ** 2 for p, s in xs) / n
            mod = [(float(p["model_yes_pct"]) / 100, s["result"] == "yes") for p, s in xs if p.get("model_yes_pct")]
            bmod = f"{sum((q - y) ** 2 for q, y in mod) / len(mod):.3f} ({len(mod)})" if mod else ""
            out.append(f"| {kind} | {n} | {won / n:.0%} | {implied:.0f}% | {prof / cost:+.0%} | {bm:.3f} | {bmod} |" if cost else
                       f"| {kind} | {n} | {won / n:.0%} | {implied:.0f}% | | {bm:.3f} | {bmod} |")
        mod = [(float(p["model_yes_pct"]), s["result"] == "yes") for p, s in done if p.get("model_yes_pct")]
        if mod:
            out += ["", "Model calibration (weather): when the model said YES had this chance, how often YES happened", "",
                    "| Model YES chance | Picks | YES happened |", "|---|---|---|"]
            for lo, hi in ((0, 10), (10, 20), (20, 35), (35, 50), (50, 101)):
                b = [y for q, y in mod if lo <= q < hi]
                if b:
                    out.append(f"| {lo}-{min(hi, 100)}% | {len(b)} | {sum(b) / len(b):.0%} |")
        out += ["", "Brier score: average squared miss of a probability (0 = perfect, 0.25 = coin flip). "
                "The model is useful where its Brier is below the market's."]
    open(os.path.join(data_dir, "scorecard.md"), "w").write("\n".join(out) + "\n")
    return len(done)
