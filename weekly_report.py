"""
Weekly summary of settled picks. Run by .github/workflows/weekly.yml, which
opens a GitHub issue with this text. GitHub emails the issue to the repo owner.

Also writes data/results_by_series.csv (all time wins/losses per series) so we
can see which kinds of markets actually make money.
"""

import csv
import math
import datetime as dt
import os
import sys
from collections import defaultdict

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SETTLE = os.path.join(DATA, "settlements.csv")
EQUITY = os.path.join(DATA, "equity.csv")


def parse(ts):
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def edge_vs_price(rows):
    """Win rate vs the win rate the prices implied. For a NO pick bought at 90c the
    price implies a 90% chance to win. Positive edge = the engine beats the market."""
    n, wins, implied = 0, 0, 0.0
    for r in rows:
        try:
            count = float(r.get("no_count") or 0) + float(r.get("yes_count") or 0)
            if count <= 0:
                continue
            implied += int(r["cost_c"]) / count / 100
            wins += 1 if r["outcome"] == "win" else 0
            n += 1
        except (ValueError, KeyError):
            continue
    if n == 0:
        return n, None, None
    return n, wins / n, implied / n


def wilson(wins, n, z=1.96):
    """95% range for the true win rate given wins out of n."""
    if n == 0:
        return 0.0, 1.0
    p = wins / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def edge_line(label, rows):
    n, won, imp = edge_vs_price(rows)
    if n < 10:
        return f"**{label}:** not enough settled picks yet to judge ({n} of 10 needed)"
    edge = (won - imp) * 100
    lo, hi = wilson(round(won * n), n)
    if lo > imp:
        verdict = "beating the market, and not just luck"
    elif hi < imp:
        verdict = "losing to the market, and not just bad luck"
    else:
        verdict = "too early to tell apart from luck"
    return (f"**{label}:** won {won:.0%} (likely range {lo:.0%} to {hi:.0%}) vs {imp:.0%} "
            f"implied by price, edge {edge:+.1f} pts over {n} picks: {verdict}")


def bucket_table(rows):
    """All time results by the YES price we pick against, in 5c buckets."""
    buckets = {}
    for r in rows:
        try:
            count = float(r.get("no_count") or 0) + float(r.get("yes_count") or 0)
            if count <= 0:
                continue
            paid = int(r["cost_c"]) / count               # NO price paid, cents
            yes = 100 - paid
            lo = int(yes // 5 * 5)
            key = f"{lo}-{lo + 4}c"
            b = buckets.setdefault(key, [0, 0, 0.0, 0])
            b[0] += 1
            b[1] += 1 if r["outcome"] == "win" else 0
            b[2] += paid / 100
            b[3] += int(r["profit_c"])
        except (ValueError, KeyError):
            continue
    out = [["yes_price_bucket", "picks", "won", "implied", "low_95", "high_95", "profit_usd"]]
    for key in sorted(buckets, key=lambda k: int(k.split("-")[0])):
        n, w, imp, prof = buckets[key]
        lo, hi = wilson(w, n)
        out.append([key, n, f"{w / n:.3f}", f"{imp / n:.3f}", f"{lo:.3f}", f"{hi:.3f}", f"{prof / 100:.2f}"])
    return out


def read_csv(name):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def recent(rows, field, cutoff):
    out = []
    for r in rows:
        try:
            if parse(r[field]) >= cutoff:
                out.append(r)
        except (KeyError, ValueError):
            continue
    return out


def fill_line(rows):
    """Average move in our favour one hour after a fill. Negative = picked off."""
    moves = [float(r["move_c"]) for r in rows if r.get("move_c") not in (None, "")]
    if not moves:
        return None
    avg = sum(moves) / len(moves)
    if len(moves) < 10:
        return f"**After fills:** prices moved {avg:+.1f}c on average an hour later over {len(moves)} fills (too few to judge yet)"
    verdict = ("prices tend to move against us right after fills, so better informed traders may be taking our orders"
               if avg < -1 else "no sign of our orders being picked off")
    return f"**After fills:** prices moved {avg:+.1f}c on average an hour later over {len(moves)} fills ({verdict})"


def clv_line(rows):
    """Closing line value for sports picks."""
    vals = [float(r["clv_c"]) for r in rows if r.get("clv_c") not in (None, "")]
    if not vals:
        return None
    avg = sum(vals) / len(vals)
    if len(vals) < 10:
        return f"**Sports vs closing line:** {avg:+.1f} pts on average over {len(vals)} picks (too few to judge yet)"
    verdict = "beating the closing line" if avg > 0 else "not beating the closing line"
    return f"**Sports vs closing line:** {avg:+.1f} pts on average over {len(vals)} picks ({verdict})"


# What the real trade tape backtest said each type should earn per $1 pick (Dec 2026)
EXPECTED = {"weather": (95.9, 0.6), "weather middle": (70.0, 10.0), "politics": (94.5, 7.1), "elections": (91.7, 5.1),
            "culture": (94.1, 1.9), "financial": (91.2, 6.3)}
JUDGE_FROM = "2026-12-01T16:00"          # when the current rules went live
# the owner's Google Sheet (only opens for accounts it is shared with)
SHEET_URL = "https://docs.google.com/spreadsheets/d/1ppWXMCZufVL0BE4gPo-19POPrw5xgJvzltj7lSy3Slc/edit#gid=0"


def expected_table(rows):
    """Real results per type since the current rules went live, next to the backtest."""
    import json
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import rules
    try:
        cats = json.load(open(os.path.join(DATA, "state.json"))).get("series_cat", {})
    except (OSError, ValueError):
        cats = {}
    first = {}
    for r in read_csv("engine_log.csv"):
        if r.get("action") == "buy_no" and r.get("ticker"):
            first.setdefault(r["ticker"], r.get("time", ""))
    new = {t for t, ts in first.items() if ts >= JUDGE_FROM}   # bought under the current rules
    by = defaultdict(list)
    for r in rows:
        if r["ticker"] not in new:
            continue
        s = r["ticker"].split("-")[0]
        t = rules.classify(s, (cats.get(s) or {}).get("c", ""))
        try:                                   # middle brackets: NO bought under 85c a contract
            if t == "weather" and int(r["cost_c"]) < 85 * float(r["no_count"]):
                t = "weather middle"
        except (KeyError, ValueError):
            pass
        by[t].append(r)
    if not by:
        return []
    out = ["", "**Real vs backtest, since the current rules went live**", "",
           "| type | picks | won | expected won | profit | expected profit |", "|---|---|---|---|---|---|"]
    for t, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        won = sum(r["outcome"] == "win" for r in rs) / len(rs) * 100
        cost = sum(int(r["cost_c"]) for r in rs)
        prof = sum(int(r["profit_c"]) for r in rs) / cost * 100 if cost else 0
        ew, ep = EXPECTED.get(t, (None, None))
        out.append(f"| {t} | {len(rs)} | {won:.1f}% | {f'{ew:.1f}%' if ew else 'n/a'} | {prof:+.1f}% | "
                   f"{f'{ep:+.1f}%' if ep is not None else 'n/a'} |")
    n = sum(len(v) for v in by.values())
    out.append("")
    out.append(f"Under 100 picks per type this is mostly luck. Stop rule: at 300 picks ({n} so far), "
               "if overall profit is below zero the engine pauses itself and emails you.")
    return out


def main():
    rows = []
    if os.path.exists(SETTLE):
        with open(SETTLE) as f:
            rows = list(csv.DictReader(f))

    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    week = [r for r in rows if r["settled_time"] and parse(r["settled_time"]) >= cutoff]
    wins = sum(1 for r in week if r["outcome"] == "win")
    losses = len(week) - wins
    profit = sum(int(r["profit_c"]) for r in week) / 100

    balance = None
    if os.path.exists(EQUITY):
        with open(EQUITY) as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
        if lines:
            balance = float(lines[-1].split(",")[1])

    # all time breakdown by series, for tuning later
    by_series = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        s = r["ticker"].split("-")[0]
        by_series[s][0 if r["outcome"] == "win" else 1] += 1
        by_series[s][2] += int(r["profit_c"])
    with open(os.path.join(DATA, "results_by_series.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["series", "wins", "losses", "profit_usd"])
        for s, (wn, ls, pc) in sorted(by_series.items(), key=lambda x: x[1][2]):
            w.writerow([s, wn, ls, f"{pc / 100:.2f}"])

    with open(os.path.join(DATA, "results_by_bucket.csv"), "w", newline="") as f:
        csv.writer(f).writerows(bucket_table(rows))

    title = f"Kapp weekly: {len(week)} picks, {wins} wins, {losses} losses"
    body = [
        f"**Picks settled this week:** {len(week)}",
        f"**Wins:** {wins}",
        f"**Losses:** {losses}",
        f"**Profit this week:** ${profit:+.2f}",
    ]
    if balance is not None:
        body.append(f"**Balance now:** ${balance:.2f}")
    body.append(edge_line("Edge this week", week))
    body.append(edge_line("Edge all time", rows))
    for line in (fill_line(recent(read_csv("fill_quality.csv"), "fill_time", cutoff)),
                 clv_line(recent(read_csv("clv.csv"), "game_start", cutoff))):
        if line:
            body.append(line)
    body += expected_table(rows)
    body.append("")
    body.append(f"**[Open the dashboard]({SHEET_URL})** (balance, profit and charts) · "
                f"[every pick]({SHEET_URL.replace('gid=0', 'gid=900100')})")
    owner = os.environ.get("REPORT_MENTION", "")
    if owner:
        body.append(f"\n@{owner}")

    with open(os.environ.get("REPORT_TITLE_FILE", "report_title.txt"), "w") as f:
        f.write(title)
    with open(os.environ.get("REPORT_BODY_FILE", "report_body.md"), "w") as f:
        f.write("\n".join(body) + "\n")
    print(title)
    print("\n".join(body))


if __name__ == "__main__":
    sys.exit(main())
