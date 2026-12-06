"""Weather tail execution study: fees, winter vs rest of year, and capital tied up (Dec 6 2026).

Fills: only orders that surely filled (a YES buyer paid more than our price). Queue-aware
fills were within 0.1% of this in both years (see weather_sure_fills_*.txt).
Fees: Kalshi weather series charge makers nothing (fee schedule effective Jul 7 2026 lists no
weather series; the API fee_type of all 49 weather series is plain 'quadratic'; 60 live weather
settlements paid $0 in fees). A "what if" column charges the 0.0175 maker formula anyway,
rounded up per order of ORDER_N contracts.
Capital: a resting buy order reserves its full cost (it counts toward the 70% cap in the
engine), from placement until it fills or expires; a filled order then stays at risk until
the market ends. Return per capital-day = profit / (cost x days reserved or held).

Run: python data/analysis/weather_execution.py <picks.csv> [<picks.csv> ...]
     (BT_FILL_DEEP=1 BT_FILL_HOURS=48 weather backtest output)
"""
import math, sys
import numpy as np
import pandas as pd

ORDER_N = 6                    # about $5.50 at 92c: 3% of ~$190 equity
CONFIGS = [(0, 0.5), (0, 24), (2, 24), (3, 48), (4, 48), (5, 48)]


def load(path):
    d = pd.read_csv(path, low_memory=False)
    w = d[(d.type == "weather") & (d.band == "2-4.5")].copy()
    w["ts"] = pd.to_datetime(w.entry, utc=True)
    w["win"] = (w.result == "no").astype(int)
    w["season"] = np.where(w.ts.dt.month.isin([12, 1, 2]), "winter", "mar-nov")
    w["year"] = np.where(w.ts < pd.Timestamp("2025-12-05", tz="UTC"), "year before", "last year")
    return w


def score(w, off, life, fee_rate=0.0):
    c = w[f"f{off}_through"]
    hit = c.notna() & (c <= life)
    p = (w.no_price - off).astype(float)
    fee = np.ceil(fee_rate * ORDER_N * (p / 100) * (1 - p / 100) * 100 - 1e-9) / ORDER_N if fee_rate else 0.0
    prof = np.where(hit, np.where(w.win == 1, 100 - p, -p) - fee, 0.0)
    hl = w.hours_left.astype(float)
    rest_h = np.where(hit, c.fillna(0), np.minimum(life, hl))     # cash reserved by the resting order
    hold_h = np.where(hit, np.maximum(hl - c.fillna(0), 0), 0)    # then held until the market ends
    cap_days = p * (rest_h + hold_h) / 24
    return hit, prof, p, cap_days


def table(w, fee_rate=0.0):
    out = []
    for (yr, se), g in w.groupby(["year", "season"]):
        for off, life in CONFIGS:
            hit, prof, p, capd = score(g, off, life, fee_rate)
            n = int(hit.sum())
            out.append({"period": f"{yr}, {se}", "order": f"{off}c under, {life:g}h", "orders": len(g),
                        "filled": n, "win": g.win[hit].mean(),
                        "roi": prof.sum() / p[hit].sum() * 100 if n else np.nan,
                        "c_per_order": prof.sum() / len(g),
                        "ret_per_cap_day": prof.sum() / capd.sum() * 100,
                        "cap_days_per_order": capd.mean() / 100})
    return pd.DataFrame(out)


def main():
    w = pd.concat([load(p) for p in sys.argv[1:]]).drop_duplicates(["ticker", "entry"])
    print(f"{len(w)} weather tail orders, {w.ts.min():%Y-%m-%d} to {w.ts.max():%Y-%m-%d}; "
          "winter = Dec, Jan, Feb\n")
    t0, t1 = table(w), table(w, 0.0175)
    t0["roi_if_maker_fee"] = t1.roi
    print("| period | order | orders | filled | win | ROI | ROI if a maker fee applied | cents per order | "
          "return per $ per day reserved | $-days reserved per $1 order |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in t0.itertuples():
        print(f"| {r.period} | {r.order} | {r.orders} | {r.filled / r.orders:.0%} | {r.win:.1%} | {r.roi:+.2f}% "
              f"| {r.roi_if_maker_fee:+.2f}% | {r.c_per_order:+.2f}c | {r.ret_per_cap_day:+.3f}% | {r.cap_days_per_order:.2f} |")
    # capacity under the 70% cap
    lw = w[w.year == "last year"]
    days = (lw.ts.max() - lw.ts.min()).days or 1
    print(f"\nLast year: {len(lw) / days:.0f} qualifying tail orders a day across all weather markets.")
    for off, life in CONFIGS:
        hit, prof, p, capd = score(lw, off, life)
        need = capd.sum() / 100 / days                 # $ reserved on an average day if every order were 1 contract
        print(f"{off}c under, {life:g}h: 1 contract per order ties up ${need:.0f} on an average day "
              f"and earns ${prof.sum() / 100 / days:.2f} a day")


if __name__ == "__main__":
    main()
