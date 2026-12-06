"""Score the shadow test of late near-certain favorites (log only, started Dec 6 2026).

Reads data/shadow_late_favorites.csv, looks up each market's result on Kalshi's public API
(no keys), and reports what buying YES at the logged ask would have earned after the 7% taker
fee, rounded up per order of ORDER_N contracts.

Many logged markets share one event (e.g. several BTC strikes ending the same hour), and those
win or lose together, so the event, not the market, is the unit: results are shown per market
and per event (one equal-weight bet per event), with a bootstrap over events.

Run where Kalshi's API is reachable (Joan's PC research workspace or GitHub Actions):
    python data/analysis/shadow_late_favorites_score.py [shadow.csv]
Writes data/research/shadow_late_favorites_score.md and, one row per logged ticker, the result as
downloaded (we never bought these, so they are not in settlements.csv):
data/research/shadow_late_favorites_results.csv.
"""
import collections, csv, math, os, random, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER_N = 5
TAKER = 0.07


def fee_c(price_c, n=ORDER_N):
    p = price_c / 100
    return math.ceil(TAKER * n * p * (1 - p) * 100 - 1e-9) / n


def event_of(ticker):
    return ticker.rsplit("-", 1)[0]


def fetch_result(ticker):
    """'yes' or 'no' once settled, None while open, 'void' if Kalshi voided it, 'error' when the
    market could not be read (network, rate limit or unknown ticker): an error is never taken
    for "not settled yet", so a broken lookup cannot quietly shrink the sample."""
    import requests
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    import endpoints
    for path in (f"/trade-api/v2/markets/{ticker}", f"/trade-api/v2/historical/markets/{ticker}"):
        for attempt in range(3):
            try:
                r = requests.get(endpoints.API + path, timeout=20)
            except Exception:
                r = None
            if r is not None and r.status_code == 404:
                break                            # archived markets live under /historical
            if r is None or r.status_code == 429 or r.status_code >= 500:
                time.sleep(1 + 2 * attempt)
                continue
            if not r.ok:
                return "error"
            res = (r.json().get("market") or {}).get("result") or ""
            if res in ("yes", "no"):
                return res
            return "void" if res in ("void", "voided", "canceled", "cancelled") else None
    return "error"


def first_rows(rows):
    """One row per ticker, the earliest: the engine logs each market once, but a restart that
    loses its memory of logged markets could log one again, and that must not count twice."""
    out, seen = [], set()
    for r in sorted(rows, key=lambda r: r.get("time", "")):
        if r["ticker"] not in seen:
            seen.add(r["ticker"])
            out.append(r)
    return out


def score(rows, get_result=fetch_result):
    """rows: dicts from the shadow log. Returns (per_market, per_event, counts) where counts has
    pending (not settled yet), void, error (could not read) and duplicates (rows dropped)."""
    uniq = first_rows(rows)
    per_market = []
    counts = {"pending": 0, "void": 0, "error": 0, "duplicates": len(rows) - len(uniq)}
    for r in uniq:
        res = get_result(r["ticker"])
        if res is None:
            counts["pending"] += 1
            continue
        if res in ("void", "error"):
            counts[res] += 1
            continue
        pay = float(r["would_pay_c"])
        cost = pay + fee_c(pay)
        per_market.append({"ticker": r["ticker"], "event": event_of(r["ticker"]), "cat": r["category"],
                           "cost": cost, "profit": (100 if res == "yes" else 0) - cost, "win": res == "yes"})
    ev = collections.defaultdict(list)
    for x in per_market:
        ev[x["event"]].append(x)
    per_event = [{"event": k, "cat": v[0]["cat"], "roi": sum(x["profit"] for x in v) / sum(x["cost"] for x in v),
                  "loss": any(not x["win"] for x in v)} for k, v in ev.items()]
    return per_market, per_event, counts


RESULT_FIELDS = ["ticker", "event", "category", "logged_at", "would_pay_c", "result", "checked_at"]


def write_results(rows, looked, dest):
    """One row per logged ticker: yes / no / open / void / error, and when it was checked."""
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RESULT_FIELDS)
        w.writeheader()
        for r in rows:
            res = looked.get(r["ticker"], "error")
            w.writerow({"ticker": r["ticker"], "event": event_of(r["ticker"]), "category": r.get("category", ""),
                        "logged_at": r.get("time", ""), "would_pay_c": r.get("would_pay_c", ""),
                        "result": "open" if res is None else res, "checked_at": now})


def boot(vals, n=2000, seed=1):
    if len(vals) < 2:
        return (float("nan"), float("nan"))
    rnd = random.Random(seed)
    m = sorted(sum(rnd.choice(vals) for _ in vals) / len(vals) for _ in range(n))
    return m[int(0.05 * n)], m[int(0.95 * n)]


def report(per_market, per_event, counts):
    out = ["# Shadow test: late near-certain favorites, scored", "",
           f"Settled markets: {len(per_market)}; not settled yet: {counts['pending']}; voided: {counts['void']}; "
           f"events: {len(per_event)}; duplicate log rows dropped: {counts['duplicates']}.", ""]
    if counts["error"]:
        out += [f"**Not trustworthy yet: {counts['error']} market(s) could not be read from Kalshi. "
                "Rerun before using these numbers.**", ""]
    if per_market:
        roi_m = sum(x["profit"] for x in per_market) / sum(x["cost"] for x in per_market)
        out.append(f"* Per market: win {sum(x['win'] for x in per_market) / len(per_market):.1%}, "
                   f"ROI {roi_m:+.2%} after the taker fee.")
    if per_event:
        rois = [e["roi"] for e in per_event]
        lo, hi = boot(rois)
        out.append(f"* Per event (one bet each): ROI {sum(rois) / len(rois):+.2%} [90%: {lo:+.2%} to {hi:+.2%}], "
                   f"events with a loss: {sum(e['loss'] for e in per_event)}.")
        out += ["", "| category | events | markets | ROI per event |", "|---|---|---|---|"]
        cats = collections.defaultdict(list)
        for e in per_event:
            cats[e["cat"]].append(e["roi"])
        cm = collections.Counter(x["cat"] for x in per_market)
        for c, v in sorted(cats.items(), key=lambda kv: -len(kv[1])):
            out.append(f"| {c} | {len(v)} | {cm[c]} | {sum(v) / len(v):+.2%} |")
    out += ["", "The backtest expected about +1.7% to +2.2% per bet, with roughly 1 loss in 100 bets. "
            "Two weeks gives only a few dozen independent events, so this checks for a gross mismatch, "
            "not a precise edge."]
    return "\n".join(out) + "\n"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "shadow_late_favorites.csv")
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    looked = {}

    def lookup(t):                                # remember each answer for the per-ticker file
        looked[t] = fetch_result(t)
        return looked[t]

    per_market, per_event, counts = score(rows, get_result=lookup)
    write_results(first_rows(rows), looked,
                  os.path.join(HERE, "..", "research", "shadow_late_favorites_results.csv"))
    text = report(per_market, per_event, counts)
    os.makedirs(os.path.join(HERE, "..", "research"), exist_ok=True)
    open(os.path.join(HERE, "..", "research", "shadow_late_favorites_score.md"), "w", encoding="utf-8").write(text)
    print(text)
    sys.exit(2 if counts["error"] else 0)     # a run with unread markets is not a result


if __name__ == "__main__":
    main()
