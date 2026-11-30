"""
Weekly summary of settled bets. Run by .github/workflows/weekly.yml, which
opens a GitHub issue with this text. GitHub emails the issue to the repo owner.

Also writes data/results_by_series.csv (all time wins/losses per series) so we
can see which kinds of markets actually make money.
"""

import csv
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
    """Win rate vs the win rate the prices implied. For a NO bet bought at 90c the
    price implies a 90% chance to win. Positive edge = the bot beats the market."""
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


def edge_line(label, rows):
    n, won, imp = edge_vs_price(rows)
    if n < 10:
        return f"**{label}:** not enough settled bets yet to judge ({n} of 10 needed)"
    edge = (won - imp) * 100
    verdict = "beating the market" if edge > 0 else "not beating the market"
    return (f"**{label}:** won {won:.0%} vs {imp:.0%} implied by price, "
            f"edge {edge:+.1f} pts over {n} bets ({verdict})")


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

    title = f"Kalshi weekly: {len(week)} bets, {wins} wins, {losses} losses"
    body = [
        f"**Bets settled this week:** {len(week)}",
        f"**Wins:** {wins}",
        f"**Losses:** {losses}",
        f"**Profit this week:** ${profit:+.2f}",
    ]
    if balance is not None:
        body.append(f"**Balance now:** ${balance:.2f}")
    body.append(edge_line("Edge this week", week))
    body.append(edge_line("Edge all time", rows))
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
