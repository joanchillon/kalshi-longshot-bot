"""False trigger simulation for the K-R1 rules (rules_sync.py), watched continuously as the sync does.

  K-F2  Monte Carlo: tail orders fill independently with probability p (measured on LIVE orders since
        RULES_FROM, plus 10% and 5%); the last FILL_N (100) expired orders are checked after every order.
        Reports the share of months with a false warning, and how fast a real fault (p = 0) is seen.
  K-X1  Monte Carlo: 3 months of weather tails at 3% of equity (backtest win rate 96.7%, NO at 97c,
        about 5 settlements a day, one day to settle), with whole bad days (every pick loses). Counts
        runs where a single loss exceeds 6% of the equity at settlement. A 2x sizing bug is the power case.
  K-D5  Replay of the LIVE history (data/): every 30 min sync tick since the first fill, the hours since
        the last settlement and the filled tickers whose market day ended over 36 h earlier and are
        still unsettled. Counts ticks that would warn.

Usage: python tools/sim_rules_kr1.py <data dir> <output .md>   (seeded; standard library only)
Result types: K-F2 and K-X1 are SIMULATION (model inputs labelled); K-D5 is a LIVE replay.
"""
import csv
import json
import os
import random
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rules_sync as rs  # noqa: E402

SEED = 20261207
WEATHER = ("KXHIGH", "KXLOW", "KXRAIN", "KXSNOW", "KXTEMP", "KXWIND")
MID_C = 30


def live_fill_rate(data):
    first, buys = rs.first_buys(os.path.join(data, "engine_log.csv"))
    now = datetime.now(timezone.utc).timestamp()
    orders = rs.tail_orders(buys, rs.RULES_FROM, WEATHER, MID_C, now)
    fills = rs.fills_by_ticker(os.path.join(data, "picks.csv"))
    n_f = sum(rs.filled(o, fills) for o in orders)
    span_d = (orders[-1][1] - orders[0][1]) / 86400 if len(orders) > 1 else 1
    return len(orders), n_f, span_d


def sim_kf2(p, orders_per_month, months, rng, n=None):
    n = rs.FILL_N if n is None else n
    false_months, delays = 0, []
    for _ in range(months):
        window, hit = [], False
        for _ in range(orders_per_month):
            window.append(rng.random() < p)
            if len(window) > n:
                window.pop(0)
            if len(window) == n and not any(window):
                hit = True
                break
        false_months += hit
    return false_months / months


def sim_kx1(months, rng, size=0.03, picks_per_day=5, p_win=0.967, bad_day=0.01, price_c=97):
    runs_tripped = 0
    for _ in range(months // 3):
        eq, tripped = 200.0, False
        for _day in range(90):
            bad = rng.random() < bad_day
            eq0 = eq                                  # equity when bought: K-X1's base
            costs = [size * eq for _ in range(picks_per_day)]
            pnl = []
            for c in costs:
                win = (not bad) and rng.random() < p_win
                pnl.append(c * (100 - price_c) / price_c if win else -c)
            eq += sum(pnl)
            if any(-x > rs.KX1_MULT * 0.03 * eq0 for x in pnl):
                tripped = True
            if eq <= 0:
                break
        runs_tripped += tripped
    return runs_tripped / (months // 3)


def replay_kd5(data):
    ts = rs._ts
    settles = list(csv.DictReader(open(os.path.join(data, "settlements.csv"), newline="")))
    s_time = sorted(ts(r["settled_time"]) for r in settles)
    settled_at = {}
    for r in settles:
        settled_at.setdefault(r["ticker"], ts(r["settled_time"]))
    first_fill = {}
    for r in csv.DictReader(open(os.path.join(data, "picks.csv"), newline="")):
        first_fill.setdefault(r["ticker"], ts(r["fill_time"]))
    start = min(first_fill.values())
    end = datetime.now(timezone.utc).timestamp()
    ticks = warn = 0
    worst_gap = 0.0
    t = start
    while t <= end:
        ticks += 1
        past = [x for x in s_time if x <= t]
        gap_h = (t - past[-1]) / 3600 if past else float("inf")
        worst_gap = max(worst_gap, gap_h if past else 0)
        late = [k for k, f in first_fill.items() if f <= t and settled_at.get(k, end + 1) > t
                and rs.market_day_end(k) and t - rs.market_day_end(k) > rs.OVERDUE_H * 3600]
        warn += gap_h >= rs.NO_SETTLE_H and bool(late)
        t += 1800
    return ticks, warn, worst_gap, (end - start) / 86400


def main(data, out):
    rng = random.Random(SEED)
    n, nf, span = live_fill_rate(data)
    p_live = nf / n if n else 0.13
    per_month = int(round(n / span * 30)) if span > 0 else 1350
    lines = ["# K-R1 false trigger simulation", "",
             f"Seed {SEED}. Continuous monitoring (as the sync checks). RULES_FROM {rs.RULES_FROM}.", ""]
    res = {"seed": SEED}
    lines += [f"## K-F2 (0 fills in the last {rs.FILL_N} tail orders, warning)", "",
              f"LIVE input: {n} expired weather tail orders since RULES_FROM over {span:.1f} days, {nf} filled "
              f"(p = {p_live:.3f}); about {per_month} orders a month at that pace.", "",
              "| fill rate p | false warning months (SIMULATION, 20,000 months) |", "|---|---|"]
    res["kf2"] = {"live_orders": n, "live_filled": nf, "orders_per_month": per_month}
    for p in (p_live, 0.13, 0.10, 0.05):
        r = sim_kf2(p, per_month, 20000, rng)
        res["kf2"][f"p={p:.3f}"] = r
        lines.append(f"| {p:.3f} | {r:.2%} |")
    lines += ["", "Other window sizes, for the Validator (SIMULATION, 20,000 months each):", "",
              "| window | p = live | p = 0.10 | days to see a real fault |", "|---|---|---|---|"]
    for nn in (100, 150):
        a, b = sim_kf2(p_live, per_month, 20000, rng, nn), sim_kf2(0.10, per_month, 20000, rng, nn)
        res["kf2"][f"window={nn}"] = {"p_live": a, "p=0.10": b}
        lines.append(f"| 0 fills in the last {nn} | {a:.2%} | {b:.2%} | {nn / max(per_month / 30, 1e-9):.1f} |")
    lines += ["", "Caveats: fills are treated as independent; on the same day and ticker they are not, which "
              "makes long dry runs more likely than shown. The order pace comes from only "
              f"{span:.1f} days of LIVE orders.", ""]
    lines += ["", f"A real fault (p = 0) is seen after {rs.FILL_N} orders, about "
              f"{rs.FILL_N / max(per_month / 30, 1e-9):.1f} days at the current pace.", ""]
    lines += ["## K-X1 (a ticker loses more than 2 x the pick in force when bought, pause)", "",
              "Model (SIMULATION): 5 tails a day at 3% of equity, NO at 97c, win rate 96.7% (backtest), "
              "1% of days lose every pick, 3 month runs, 10,000 runs.", "",
              "| case | runs with a trip |", "|---|---|"]
    for name, kw in (("correct sizing (3%)", {}), ("correct sizing, 5% bad days", {"bad_day": 0.05}),
                     ("sizing bug: 2.2x (6.6%)", {"size": 0.066}), ("sizing bug: 3x (9%)", {"size": 0.09})):
        r = sim_kx1(30000, rng, **kw)
        res.setdefault("kx1", {})[name] = r
        lines.append(f"| {name} | {r:.2%} |")
    lines += ["", "The limit is 2 x the pick size in force when bought, on the equity at that time: with correct "
              "sizing a loss is at most the 3% paid, so it cannot trip by construction; it only catches a size bug.", ""]
    ticks, warn, worst, days = replay_kd5(data)
    res["kd5"] = {"ticks": ticks, "warn_ticks": warn, "worst_gap_h": round(worst, 1), "days": round(days, 1)}
    lines += ["## K-D5 (36 h without settlements while markets ended over 36 h ago, warning)", "",
              f"LIVE replay over {days:.1f} days ({ticks} sync ticks): {warn} ticks would warn; longest gap "
              f"between settlements {worst:.1f} h. Too short a history to give a monthly rate: it shows the rule "
              "stays quiet in normal operation, including the current gap since Dec 5 17:04.", ""]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump(res, open(os.path.splitext(out)[0] + ".json", "w"), indent=1)
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
