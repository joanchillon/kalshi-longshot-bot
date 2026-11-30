"""
Called by GitHub Actions every hour. The Render server trades on its own;
this syncs with it: sends the saved state, DRY_RUN and losing series, and
saves everything it did since the last sync into data/ (committed to the repo).

Needs env vars BOT_URL (e.g. https://kalshi-bot-xxxx.onrender.com) and RUN_TOKEN.
"""

import json
import os
import sys
import time

import requests

URL = os.environ["BOT_URL"].rstrip("/")
TOKEN = os.environ["RUN_TOKEN"]
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(DATA, exist_ok=True)

STATE = os.path.join(DATA, "state.json")
PAUSE = os.path.join(DATA, "PAUSED.flag")
LOG = os.path.join(DATA, "bot_log.csv")
EQUITY = os.path.join(DATA, "equity.csv")
HEADER = "time,action,ticker,no_price_c,count,cost_usd,net_return,note"


def wake():
    """Free Render servers sleep; the first request can take about a minute."""
    for attempt in range(12):
        try:
            if requests.get(URL, timeout=30).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(10)
    sys.exit("Render server did not wake up.")


def main():
    wake()
    state = {}
    if os.path.exists(STATE):
        with open(STATE) as f:
            state = json.load(f)
    dry = os.environ.get("DRY_RUN", "true").strip().lower() not in ("false", "0", "no")
    import edges
    blocked = sorted(edges.blocked_series(os.path.join(DATA, "settlements.csv"),
                                          state.get("series_cat")))
    bot_tickers = set()
    if os.path.exists(LOG):
        import csv
        with open(LOG) as f:
            for row in csv.DictReader(f):
                if row.get("action") == "buy_no":
                    bot_tickers.add(row["ticker"])
    payload = {"state": state, "paused": os.path.exists(PAUSE), "dry_run": dry,
               "blocked": blocked, "bot_tickers": sorted(bot_tickers)}

    r = requests.post(f"{URL}/sync", json=payload, timeout=120,
                      headers={"Authorization": f"Bearer {TOKEN}"})
    if r.status_code != 200:
        sys.exit(f"Run failed: {r.status_code} {r.text[:300]}")
    out = r.json()

    print("Dry run:" if out["dry_run"] else "LIVE:", "error:", out["error"])
    for row in out["log_rows"]:
        print(row)

    if out["log_rows"]:
        new = not os.path.exists(LOG)
        with open(LOG, "a") as f:
            if new:
                f.write(HEADER + "\n")
            f.write("\n".join(out["log_rows"]) + "\n")
    if out["equity_rows"]:
        with open(EQUITY, "a") as f:
            f.write("\n".join(out["equity_rows"]) + "\n")
    with open(STATE, "w") as f:
        json.dump(out["state"], f)
    if out["paused"]:
        open(PAUSE, "w").write("paused")
    elif os.path.exists(PAUSE):
        os.remove(PAUSE)
    print("Server status:", out.get("status"))
    if out.get("settlements"):
        import kalshi_bot as kb
        added = kb.merge_settlements(os.path.join(DATA, "settlements.csv"), out["settlements"])
        print(f"Saved {added} newly settled bets.")
    if out["scan"]:
        with open(os.path.join(DATA, "last_scan.json"), "w") as f:
            json.dump(out["scan"], f, indent=2)
    if out["error"]:
        print("Last bot error on the server:", out["error"])


if __name__ == "__main__":
    main()
