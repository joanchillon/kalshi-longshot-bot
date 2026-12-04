"""Scoreboard of sports favorites by team and league, from the engine's own settled picks.

We bet NO on game favorites (YES 50-70c). Two years of backtests can't judge single teams
(about 1,500 teams, almost none favored often enough), so this builds the record live.
Writes data/team_stats.md every sync. A team or league is flagged once it has at least
MIN_BETS settled picks and lost more than FLAG_LOSS of the money staked on it.
"""
import csv
import os
from collections import defaultdict

MIN_BETS = 15
FLAG_LOSS = -0.10


def read(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def key_of(ticker):
    series, _, side = ticker.rpartition("-")
    league = ticker.split("-")[0][2:].replace("GAME", "").replace("MATCH", "")
    return league, f"{league}:{side}"


def run(data):
    settled = {r["ticker"]: r for r in read(os.path.join(data, "settlements.csv"))}
    by_team, by_league = defaultdict(lambda: [0, 0, 0.0, 0.0]), defaultdict(lambda: [0, 0, 0.0, 0.0])
    for t, s in settled.items():
        series = t.split("-")[0]
        if not series.endswith(("GAME", "MATCH")):
            continue
        cost = int(s.get("cost_c") or 0) / 100
        profit = int(s.get("profit_c") or 0) / 100
        if cost <= 0:
            continue
        league, team = key_of(t)
        for d, k in ((by_team, team), (by_league, league)):
            r = d[k]
            r[0] += 1; r[1] += s.get("outcome") == "win"; r[2] += cost; r[3] += profit

    def table(d, title):
        rows = sorted(d.items(), key=lambda kv: (-kv[1][0], kv[0]))
        out = [f"## {title}", "", "| | settled | won | staked | profit | per $1 | flag |", "|---|---|---|---|---|---|---|"]
        for k, (n, w, c, p) in rows:
            flag = "LOSING" if n >= MIN_BETS and p / c < FLAG_LOSS else ("" if n >= MIN_BETS else "too few")
            out.append(f"| {k} | {n} | {w} | ${c:.2f} | ${p:+.2f} | {p / c:+.0%} | {flag} |")
        return out

    lines = ["# Sports favorites scoreboard", "",
             f"Live settled picks only. A row is judged once it has {MIN_BETS}+ picks; LOSING = lost more than "
             f"{-FLAG_LOSS:.0%} of what was staked.", ""]
    lines += table(by_league, "By league") + [""] + table(by_team, "By team (the favorite we bet against)")
    with open(os.path.join(data, "team_stats.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    return {k: v for k, v in by_team.items() if v[0] >= MIN_BETS and v[3] / v[2] < FLAG_LOSS}


if __name__ == "__main__":
    print(run(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")))
