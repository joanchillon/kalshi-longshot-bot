"""
Data for the "Info" tab of the Kapp Google Sheet (charts and headline numbers).
Run by the GitHub sync; writes three small CSVs into data/ that the sheet imports:

  info_summary.csv  headline numbers (label, value)
  info_daily.csv    one row per day: balance, picks settled, wins, losses, profit, running profit
  info_types.csv    one row per market type: picks, wins, losses, win rate, profit
"""

import csv
import datetime as dt
import json
import os
from collections import OrderedDict, defaultdict
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")   # reporting days in Pacific time (follows daylight saving)

import rules

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
NAMES = {"weather": "Weather", "elections": "Elections", "politics": "Politics", "financial": "Stocks",
         "published": "Gas", "published_wk": "Gas/diesel weekly", "crypto": "Crypto/commodities",
         "culture": "Culture", "tech": "Tech", "sports": "Sports", "other": "Other", "mentions": "Mentions"}


def read(name):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def write(name, header, rows):
    with open(os.path.join(DATA, name), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main():
    try:
        cats = json.load(open(os.path.join(DATA, "state.json"))).get("series_cat", {})
    except (OSError, ValueError):
        cats = {}
    settled = read("settlements.csv")

    # balance at the end of each day (Pacific time, the owner's day)
    balance = OrderedDict()
    if os.path.exists(os.path.join(DATA, "equity.csv")):
        with open(os.path.join(DATA, "equity.csv")) as f:
            for line in f:
                parts = line.strip().split(",")
                if len(parts) < 2:
                    continue
                try:
                    t = dt.datetime.fromisoformat(parts[0]).astimezone(PT)
                    balance[t.date().isoformat()] = float(parts[1])
                except ValueError:
                    continue

    day = defaultdict(lambda: [0, 0, 0, 0.0])          # picks, wins, losses, profit
    by_type = defaultdict(lambda: [0, 0, 0, 0.0, 0.0])  # picks, wins, losses, profit, staked
    for r in settled:
        try:
            t = dt.datetime.fromisoformat(r["settled_time"].replace("Z", "+00:00")).astimezone(PT)
        except ValueError:
            continue
        d = t.date().isoformat()
        p = int(r.get("profit_c") or 0) / 100
        won = r.get("outcome") == "win"
        day[d][0] += 1
        day[d][1 if won else 2] += 1
        day[d][3] += p
        s = r["ticker"].split("-")[0]
        mt = NAMES.get(rules.classify(s, (cats.get(s) or {}).get("c", "")), "Other")
        try:                               # middle brackets win less often but pay more: own row
            if mt == "Weather" and int(r.get("cost_c") or 0) < 85 * float(r.get("no_count") or 0):
                mt = "Weather middle"
        except ValueError:
            pass
        bt = by_type[mt]
        bt[0] += 1
        bt[1 if won else 2] += 1
        bt[3] += p
        bt[4] += int(r.get("cost_c") or 0) / 100

    days = sorted(set(balance) | set(day))
    run, last_bal, daily = 0.0, None, []
    for d in days:
        b = balance.get(d, last_bal)
        last_bal = b
        n, w, l, p = day.get(d, [0, 0, 0, 0.0])
        run += p
        daily.append([d, b if b is not None else "", n, w, l, round(p, 2), round(run, 2)])
    write("info_daily.csv", ["Date", "Balance ($)", "Picks settled", "Won", "Lost", "Profit ($)",
                             "Running profit ($)"], daily)

    types = []
    for name, (n, w, l, p, staked) in sorted(by_type.items(), key=lambda kv: -kv[1][0]):
        types.append([name, n, w, l, round(w / n, 4) if n else "", round(p, 2),
                      round(p / staked, 4) if staked else ""])
    write("info_types.csv", ["Type", "Picks", "Won", "Lost", "Win rate", "Profit ($)", "Return"], types)

    n_all = len(settled)
    wins = sum(r.get("outcome") == "win" for r in settled)
    profit = sum(int(r.get("profit_c") or 0) for r in settled) / 100
    staked = sum(int(r.get("cost_c") or 0) for r in settled) / 100
    sheet_picks = read("picks_sheet.csv")
    open_picks = sum(1 for r in sheet_picks if r.get("Status") == "Open")
    week_ago = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    week_profit = sum(v[3] for d, v in day.items() if d > week_ago)
    summary = [
        ["Balance now ($)", last_bal if last_bal is not None else ""],
        ["Profit from settled picks ($)", round(profit, 2)],
        ["Profit last 7 days ($)", round(week_profit, 2)],
        ["Return on money pick", round(profit / staked, 4) if staked else ""],
        ["Picks settled", n_all],
        ["Win rate", round(wins / n_all, 4) if n_all else ""],
        ["Open picks", open_picks],
        ["Updated (UTC)", dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")],
    ]
    write("info_summary.csv", ["Metric", "Value"], summary)


if __name__ == "__main__":
    main()
