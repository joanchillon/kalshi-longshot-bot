"""Weather tail orders judged only on fills that surely happened (Dec 6 2026).

A resting NO at price p surely filled only if a YES taker paid MORE than 100-p ("through"):
that swept our whole price level, so queue depth no longer matters. Orders only "touched"
may or may not have filled, depending on how many contracts were ahead of us.
So "through" gives a lower bound that is immune to the queue problem, "touch" an upper bound.

Input: data/backtest_picks_trades_wide.csv (bt-v2, last 365 days, written Dec 5 2026).
Run: python data/analysis/weather_sure_fills.py [picks.csv]
With a BT_FILL_DEEP=1 file it also scores orders 3 to 5c under the bid and queue-aware fills
(filled once more than Q contracts traded at or above our price, Q = 250 / 1000 / 3000).
"""
import os, sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SPLIT = pd.Timestamp("2026-06-01", tz="UTC")


def load(path=None):
    d = pd.read_csv(path or os.path.join(HERE, "..", "backtest_picks_trades_wide.csv"), low_memory=False)
    w = d[(d.type == "weather") & (d.band == "2-4.5")].copy()
    w["ts"] = pd.to_datetime(w.entry, utc=True)
    w["half"] = np.where(w.ts < SPLIT, "H1", "H2")
    w["month"] = w.ts.dt.strftime("%Y-%m")
    w["win"] = (w.result == "no").astype(int)
    return w


def filled(w, off, life, kind):
    c = w[f"f{off}_{kind}"]
    f = w[c.notna() & (c <= life)].copy()
    f["cost"] = f.no_price - off
    f["prof"] = np.where(f.win == 1, 100 - f.cost, -f.cost)
    return f


def day_boot(f, n=500, seed=0):
    """ROI 90% interval, resampling whole days (tails on the same day share weather)."""
    rng = np.random.default_rng(seed)
    days = f.ts.dt.date.values
    groups = {k: np.where(days == k)[0] for k in np.unique(days)}
    keys = np.array(list(groups))
    prof, cost, out = f.prof.values, f.cost.values, []
    for _ in range(n):
        ii = np.concatenate([groups[k] for k in rng.choice(keys, len(keys))])
        out.append(prof[ii].sum() / cost[ii].sum() * 100)
    return np.percentile(out, [5, 95])


def main():
    w = load(sys.argv[1] if len(sys.argv) > 1 else None)
    if w.ts.max() < SPLIT:                       # an older period: split it in half by date
        mid = w.ts.min() + (w.ts.max() - w.ts.min()) / 2
        w["half"] = np.where(w.ts < mid, "H1", "H2")
    print(f"{len(w)} weather tail orders, {w.ts.min():%Y-%m-%d} to {w.ts.max():%Y-%m-%d}\n")
    print("| order | life | fills counted | half | filled | win | ROI [90%] | cents per order placed |")
    print("|---|---|---|---|---|---|---|---|")
    for off, life in [(0, 0.5), (0, 24), (1, 24), (2, 0.5), (2, 4), (2, 24)]:
        for kind in ("through", "touch"):
            for h in ("H1", "H2"):
                s = w[w.half == h]
                f = filled(s, off, life, kind)
                lo, hi = day_boot(f, 300)
                roi = f.prof.sum() / f.cost.sum() * 100
                print(f"| join-{off}c | {life}h | {kind} | {h} | {len(f) / len(s):.0%} | {f.win.mean():.1%} "
                      f"| {roi:+.2f}% [{lo:+.2f}, {hi:+.2f}] | {f.prof.sum() / len(s):+.2f}c |")
    if "f3_through" in w:
        print("\n| order | life | fill rule | half | filled | win | ROI [90%] | cents per order placed |")
        print("|---|---|---|---|---|---|---|---|")
        for off in range(6):
            for life in (0.5, 4, 24, 48):
                for kind in ["through"] + [f"q{q}" for q in (250, 1000, 3000)]:
                    if f"f{off}_{kind}" not in w:
                        continue
                    for h in ("H1", "H2"):
                        s = w[w.half == h]
                        f = filled(s, off, life, kind)
                        if len(f) < 30:
                            continue
                        lo, hi = day_boot(f, 200)
                        roi = f.prof.sum() / f.cost.sum() * 100
                        print(f"| join-{off}c | {life}h | {kind} | {h} | {len(f) / len(s):.0%} | {f.win.mean():.1%} "
                              f"| {roi:+.2f}% [{lo:+.2f}, {hi:+.2f}] | {f.prof.sum() / len(s):+.2f}c |")
    for off, life in [(0, 0.5), (2, 24)]:
        f = filled(w, off, life, "through")
        g = f.groupby("month").agg(n=("prof", "size"), prof=("prof", "sum"), cost=("cost", "sum"))
        g["roi"] = (g.prof / g.cost * 100).round(2)
        print(f"\nBy month, join-{off}c, {life}h, sure fills only: positive in {(g.roi > 0).sum()} of {len(g)} months")
        print(g[["n", "roi"]].to_string())


if __name__ == "__main__":
    main()
