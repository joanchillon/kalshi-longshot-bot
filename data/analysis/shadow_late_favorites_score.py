"""Score the shadow test of late near-certain favorites (log only, started Dec 6 2026).

Reads data/shadow_late_favorites.csv, looks up each market's result on Kalshi's public API
(no keys), and reports what buying YES at the logged ask would have earned after the 7% taker
fee, rounded up per order of ORDER_N contracts.

Many logged markets share one event (e.g. several BTC strikes ending the same hour), and those
win or lose together, so the event, not the market, is the unit: results are shown per market
and per event (one equal-weight bet per event), with a bootstrap over events.

Run where Kalshi's API is reachable (Joan's PC research workspace or GitHub Actions):
    python data/analysis/shadow_late_favorites_score.py [shadow.csv]
Writes data/research/shadow_late_favorites_score.md.
"""
import collections, csv, math, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER_N = 5
TAKER = 0.07


def fee_c(price_c, n=ORDER_N):
    p = price_c / 100
    return math.ceil(TAKER * n * p * (1 - p) * 100 - 1e-9) / n


def event_of(ticker):
    return ticker.rsplit("-", 1)[0]


def fetch_result(ticker):
    import requests
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    import endpoints
    for path in (f"/trade-api/v2/markets/{ticker}", f"/trade-api/v2/historical/markets/{ticker}"):
        try:
            r = requests.get(endpoints.API + path, timeout=20)
            if r.ok:
                m = r.json().get("market") or {}
                if m.get("result") in ("yes", "no"):
                    return m["result"]
                return None                      # not settled yet
        except Exception:
            pass
    return None


def score(rows, get_result=fetch_result):
    """rows: dicts from the shadow log. Returns (per_market, per_event, pending)."""
    per_market, pending = [], 0
    for r in rows:
        res = get_result(r["ticker"])
        if res is None:
            pending += 1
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
    return per_market, per_event, pending


def boot(vals, n=2000, seed=1):
    if len(vals) < 2:
        return (float("nan"), float("nan"))
    rnd = random.Random(seed)
    m = sorted(sum(rnd.choice(vals) for _ in vals) / len(vals) for _ in range(n))
    return m[int(0.05 * n)], m[int(0.95 * n)]


def report(per_market, per_event, pending):
    out = ["# Shadow test: late near-certain favorites, scored", "",
           f"Settled markets: {len(per_market)}; not settled yet: {pending}; events: {len(per_event)}.", ""]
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
    rows = list(csv.DictReader(open(path)))
    text = report(*score(rows))
    os.makedirs(os.path.join(HERE, "..", "research"), exist_ok=True)
    open(os.path.join(HERE, "..", "research", "shadow_late_favorites_score.md"), "w").write(text)
    print(text)


if __name__ == "__main__":
    main()
