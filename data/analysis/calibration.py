"""Market price calibration across every Kalshi category (clean, independent of the bot's rules).

    python data/analysis/calibration.py /path/to/features.jsonl

Input: one row per settled market (sampled: up to 30 per series, 12 for sports, volume >= 500),
with the YES bid/ask at fixed lead times before the market's end (collector in data/analysis/
collect_markets.py). For each lead time and price bucket: how often YES actually happened vs the
price, and the profit per $1 of simply buying YES or NO at the ask (taker, 7% fee formula). Markets
ending before the split date are the "early" set, the rest the "late" set; a cell is only a candidate
if it is profitable in BOTH, after costs. Writes data/research/calibration.md."""
import collections, json, math, os, random, sys, datetime as dt

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEADS = (1, 3, 6, 12, 24, 48, 72, 168)
SPLIT = dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc).timestamp()
MIN_PRE_VOL = 100     # contracts traded in the 8 days before the snapshot
MAX_SPREAD = 6          # cents: wider books are not tradeable at a sane price


def fee(p):             # taker fee per contract, dollars, p in dollars
    return 0.07 * p * (1 - p)


def load(path):
    rows = []
    for l in open(path):
        r = json.loads(l)
        if r.get("result") not in ("yes", "no"):
            continue
        # archived candles (and live ones fetched through the archive fallback) come in dollars
        keys = [f"{s}{x}" for x in LEADS for s in "bap"]
        vals = [r[k] for k in keys if r.get(k) is not None]
        if not vals:
            continue
        dollars = (max(vals) <= 1 and any(0 < v < 1 for v in vals)) or (max(vals) <= 1 and r.get("arch"))
        if dollars:
            for k in keys:
                if r.get(k) is not None:
                    r[k] = r[k] * 100
        rows.append(r)
    return rows


def obs(rows, lead, cat=None, extra=None):
    """(price_mid, yes_ask, no_ask, outcome, end_ts, row) at this lead time."""
    out = []
    for r in rows:
        if cat and r["category"] != cat:
            continue
        b, a = r.get(f"b{lead}"), r.get(f"a{lead}")
        if b is None or a is None or not (0 < a <= 100) or b < 0 or a - b > MAX_SPREAD or a <= b:
            continue
        if (r.get(f"age{lead}") or 0) > 6:
            continue                     # stale quote
        if f"cv{lead}" in r and (r.get(f"cv{lead}") or 0) < MIN_PRE_VOL:
            continue                     # too little trading BEFORE the snapshot (selecting on total
                                         # volume would favour markets that moved, i.e. outcome bias)
        if extra and not extra(r, lead):
            continue
        out.append(((a + b) / 2, a, 100 - b, 1 if r["result"] == "yes" else 0, r["end_ts"], r))
    return out


def side_roi(xs, side):
    """Profit per $1 buying one contract on this side at the ask for every observation."""
    st = pl = 0.0
    for mid, ya, na, y, _, _ in xs:
        p = (ya if side == "yes" else na) / 100
        if p <= 0 or p >= 1:
            continue
        cost = p + fee(p)
        win = y if side == "yes" else 1 - y
        st += cost
        pl += win - cost
    return pl / st if st else None, st


def boot_ci(xs, side, n=300):
    if len(xs) < 20:
        return None
    rnd = random.Random(5)
    v = []
    for _ in range(n):
        s = [xs[rnd.randrange(len(xs))] for _ in xs]
        r, _ = side_roi(s, side)
        if r is not None:
            v.append(r)
    v.sort()
    return v[int(0.05 * len(v))], v[int(0.95 * len(v)) - 1]


BUCKETS = [(0, 3), (3, 6), (6, 10), (10, 20), (20, 35), (35, 50), (50, 65), (65, 80), (80, 90), (90, 94), (94, 97), (97, 100)]


def bucket(m):
    for lo, hi in BUCKETS:
        if lo <= m < hi:
            return f"{lo}-{hi}c"
    return None


def cell_stats(xs):
    n = len(xs)
    if not n:
        return None
    price = sum(x[0] for x in xs) / n
    freq = 100 * sum(x[3] for x in xs) / n
    ry, _ = side_roi(xs, "yes")
    rn, _ = side_roi(xs, "no")
    return {"n": n, "price": price, "freq": freq, "yes": ry, "no": rn}


def main(path):
    rows = load(path)
    cats = collections.Counter(r["category"] for r in rows)
    lines = ["# Kalshi price calibration, every category (clean sample, after taker fees)", "",
             f"{len(rows)} settled markets (up to 30 per series, 12 per sports series, volume 500+), "
             f"ends {dt.datetime.fromtimestamp(min(r['end_ts'] for r in rows), dt.timezone.utc):%Y-%m-%d} to "
             f"{dt.datetime.fromtimestamp(max(r['end_ts'] for r in rows), dt.timezone.utc):%Y-%m-%d}. Early = ended before "
             f"{dt.datetime.fromtimestamp(SPLIT, dt.timezone.utc):%Y-%m-%d}, late = after. Quotes with a spread over {MAX_SPREAD}c "
             "or older than 6h are dropped. ROI = profit per $1 buying at the ask with the 7% taker fee.", "",
             "Categories: " + ", ".join(f"{c} {n}" for c, n in cats.most_common()), ""]

    # 1. overall calibration at 24h and 3h
    for lead in (24, 3):
        xs = obs(rows, lead)
        lines += [f"## All categories, {lead}h before the end", "",
                  "| price | markets | avg price | YES happened | buy YES ROI | buy NO ROI |", "|---|---|---|---|---|---|"]
        for lo, hi in BUCKETS:
            c = cell_stats([x for x in xs if lo <= x[0] < hi])
            if c:
                lines.append(f"| {lo}-{hi}c | {c['n']} | {c['price']:.1f} | {c['freq']:.1f}% | "
                             f"{c['yes']:+.1%} | {c['no']:+.1%} |")
        lines.append("")

    # 2. candidate scan: category x lead x bucket x side, early and late both positive
    cands = []
    for cat in [c for c, n in cats.items() if n >= 300]:
        for lead in LEADS:
            xs = obs(rows, lead, cat)
            for lo, hi in BUCKETS:
                cx = [x for x in xs if lo <= x[0] < hi]
                e = [x for x in cx if x[4] < SPLIT]
                l = [x for x in cx if x[4] >= SPLIT]
                if len(e) < 60 or len(l) < 60:
                    continue
                for side in ("yes", "no"):
                    re_, _ = side_roi(e, side)
                    rl, _ = side_roi(l, side)
                    if re_ is None or rl is None:
                        continue
                    cands.append((cat, lead, f"{lo}-{hi}c", side, len(e), re_, len(l), rl, cx))
    good = [c for c in cands if c[5] > 0.02 and c[7] > 0.02]
    good.sort(key=lambda c: -min(c[5], c[7]))
    lines += ["## Cells profitable after costs in BOTH the early and the late set (2%+ each)", "",
              f"{len(cands)} cells tested (category x lead time x price x side), {len(good)} pass. "
              "With this many cells some pass by luck: about 1 in 20 of no-edge cells clear a single 90% "
              "check, so a pass here is a lead to confirm, not a result.", "",
              "| category | lead | price | buy | early n | early ROI | late n | late ROI | late 90% range |",
              "|---|---|---|---|---|---|---|---|---|"]
    for c in good[:40]:
        ci = boot_ci([x for x in c[8] if x[4] >= SPLIT], c[3])
        lines.append(f"| {c[0]} | {c[1]}h | {c[2]} | {c[3].upper()} | {c[4]} | {c[5]:+.1%} | {c[6]} | {c[7]:+.1%} | "
                     + (f"{ci[0]:+.0%} to {ci[1]:+.0%}" if ci else "") + " |")
    lines.append("")
    # how many would pass by chance: shuffle outcomes within cell (null) and count passes
    rnd = random.Random(9)
    null_pass = 0
    for c in cands:
        cx = c[8]
        ys = [x[3] for x in cx]
        # null: outcome drawn from the cell's own price (perfectly calibrated market)
        sim = [(x[0], x[1], x[2], 1 if rnd.random() < x[0] / 100 else 0, x[4], x[5]) for x in cx]
        e = [x for x in sim if x[4] < SPLIT]
        l = [x for x in sim if x[4] >= SPLIT]
        a, _ = side_roi(e, c[3])
        b, _ = side_roi(l, c[3])
        if a and b and a > 0.02 and b > 0.02:
            null_pass += 1
    lines += [f"Null check: if every market were priced exactly right, {null_pass} of these {len(cands)} cells "
              f"would still pass (vs {len(good)} real).", ""]
    # 3. a few hypotheses fixed in advance (not picked from the scan), tested early vs late
    HYP = [("late favorites: buy YES at 94-99c, 3h before the end", 3, 94, 99, "yes"),
           ("late favorites: buy YES at 94-99c, 1h before the end", 1, 94, 99, "yes"),
           ("late favorites: buy YES at 90-94c, 3h before the end", 3, 90, 94, "yes"),
           ("late underdogs: buy YES at 10-35c, 3h before the end", 3, 10, 35, "yes"),
           ("longshot NO: buy NO when YES is 3-10c, 24h before", 24, 3, 10, "no"),
           ("longshot NO: buy NO when YES is 3-10c, 3h before", 3, 3, 10, "no"),
           ("mid NO: buy NO when YES is 35-65c, 24h before", 24, 35, 65, "no")]
    lines += ["## Hypotheses fixed in advance", "",
              "| idea | set | markets | win rate | ROI after fee | 90% range | worst category (n 50+) |", "|---|---|---|---|---|---|---|"]
    for name, lead, lo, hi, side in HYP:
        xs = [x for x in obs(rows, lead) if lo <= x[0] < hi]
        for label, f in (("early", lambda x: x[4] < SPLIT), ("late", lambda x: x[4] >= SPLIT)):
            s = [x for x in xs if f(x)]
            if not s:
                continue
            r, _ = side_roi(s, side)
            ci = boot_ci(s, side)
            win = sum((x[3] if side == "yes" else 1 - x[3]) for x in s) / len(s)
            bycat = collections.defaultdict(list)
            for x in s:
                bycat[x[5]["category"]].append(x)
            worst = min(((side_roi(v, side)[0], c, len(v)) for c, v in bycat.items() if len(v) >= 50),
                        default=None)
            lines.append(f"| {name} | {label} | {len(s)} | {win:.1%} | {r:+.1%} | "
                         + (f"{ci[0]:+.1%} to {ci[1]:+.1%}" if ci else "") + " | "
                         + (f"{worst[1]} {worst[0]:+.1%} ({worst[2]})" if worst else "") + " |")
    lines.append("")
    os.makedirs(os.path.join(HERE, "data", "research"), exist_ok=True)
    open(os.path.join(HERE, "data", "research", "calibration.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1])
