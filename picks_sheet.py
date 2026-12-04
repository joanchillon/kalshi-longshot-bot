"""
Rows for the "Picks" tab of the Kapp Google Sheet: one row per market the engine got
filled in, newest first, with the result once it settles.

Reads data/picks.csv (every fill), data/fill_quality.csv (older fills, before picks.csv
existed), data/settlements.csv and data/engine_log.csv (market titles). Prints JSON:
a 2D array, header first, ready for the Sheets connector.
"""

import csv
import json
import os
import sys

import rules

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
NAMES = {"weather": "Weather", "elections": "Elections", "politics": "Politics", "financial": "Stocks",
         "published": "Gas", "published_wk": "Gas/diesel weekly", "crypto": "Crypto/commodities",
         "culture": "Culture", "tech": "Tech", "sports": "Sports", "other": "Other", "mentions": "Mentions"}
HEADER = ["Placed (UTC)", "Market", "What it is", "Type", "Contracts", "NO price (c)",
          "Cost ($)", "Status", "Settled (UTC)", "Profit ($)", "Return"]


def read(name):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def short_time(ts):
    return (ts or "")[:16].replace("T", " ")


def main():
    titles, cats = {}, {}
    for r in read("engine_log.csv"):
        if r.get("action") in ("buy_no", "would_buy_no") and "|" in (r.get("note") or ""):
            titles.setdefault(r["ticker"], r["note"].split("|", 1)[1].strip())
    try:
        cats = json.load(open(os.path.join(DATA, "state.json"))).get("series_cat", {})
    except (OSError, ValueError):
        cats = {}

    picks = {}
    for r in read("fill_quality.csv") + read("picks.csv"):
        t = r["ticker"]
        b = picks.setdefault(t, {"time": r["fill_time"], "qty": 0.0, "cost": 0.0, "old": True,
                                "paid": r.get("no_paid_c") or r.get("no_price_c")})
        b["time"] = min(b["time"], r["fill_time"])
        if "contracts" in r:                      # picks.csv rows carry size; fill_quality ones don't
            if b["old"]:
                b.update(qty=0.0, cost=0.0, old=False)
            b["qty"] += float(r["contracts"] or 0)
            b["cost"] += float(r["cost_usd"] or 0)
    settled = {}
    for r in read("settlements.csv"):
        settled[r["ticker"]] = r

    for t, s in settled.items():          # settled positions whose fill we never logged still count
        if t not in picks:
            picks[t] = {"time": s["settled_time"], "qty": 0.0, "cost": 0.0, "old": True, "paid": None}
    rows = []
    for t, b in picks.items():
        s = settled.get(t)
        series = t.split("-")[0]
        mtype = rules.classify(series, (cats.get(series) or {}).get("c", ""))
        qty, cost = b["qty"], b["cost"]
        if s and (b["old"] or not qty):
            qty = float(s.get("no_count") or 0) + float(s.get("yes_count") or 0)
            cost = int(s.get("cost_c") or 0) / 100
        price = round(cost / qty * 100, 1) if qty else (float(b["paid"]) if b.get("paid") else "")
        if s:
            profit = int(s.get("profit_c") or 0) / 100
            status = "Won" if s.get("outcome") == "win" else "Lost"
            ret = round(profit / cost, 4) if cost else ""
        else:
            profit, status, ret = "", "Open", ""
        label = NAMES.get(mtype, mtype)
        if label == "Weather" and price != "" and float(price) < 85:
            label = "Weather middle"
        rows.append([short_time(b["time"]), t, titles.get(t, ""), label, qty or "", price,
                     round(cost, 2) if cost else "", status, short_time(s["settled_time"]) if s else "",
                     profit, ret])
    rows.sort(key=lambda r: r[0], reverse=True)
    json.dump([HEADER] + rows, sys.stdout)


if __name__ == "__main__":
    main()
