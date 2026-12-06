"""Candidate: late near-certain favorites. Buy YES at the ask when the YES price is 94-99c in the last
1 to 6 hours before a market ends, with a tight, fresh quote and real trading BEFORE the snapshot.

    python data/analysis/late_favorites.py /path/to/features2.jsonl

One bet per market: the first of the 6h, 3h, 1h snapshots that qualifies. ROI after the 7% taker
fee, profit per $1 staked. Early set = markets ending before 2026-04-01, late set = after (never used
to choose these settings, which were fixed after the first look at the early set and the old file).
Writes data/research/late_favorites.md."""
import collections, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import calibration as C  # noqa: E402

HERE = C.HERE


def pick(r, lo=94, hi=99, max_spread=2, max_age=1, min_vol=100, leads=(6, 3, 1)):
    for lead in leads:
        b, a = r.get(f"b{lead}"), r.get(f"a{lead}")
        if b is None or a is None or a <= b or a - b > max_spread or (r.get(f"age{lead}") or 9) > max_age:
            continue
        if min_vol and (r.get(f"cv{lead}") or 0) < min_vol:
            continue                          # traded before the snapshot: no outcome driven selection
        m = (a + b) / 2
        if lo <= m < hi:
            return {"mid": m, "ask": a, "y": 1 if r["result"] == "yes" else 0, "end": r["end_ts"], "r": r, "lead": lead}
    return None


def metrics(xs):
    if not xs:
        return None
    st = pl = 0.0
    eq = pk = dd = 0.0
    for x in sorted(xs, key=lambda x: x["end"]):
        p = x["ask"] / 100
        cost = p + C.fee(p)
        prof = x["y"] - cost
        st += cost
        pl += prof
        eq += prof / cost
        pk = max(pk, eq)
        dd = max(dd, pk - eq)
    rnd = random.Random(3)
    sims = []
    for _ in range(400):
        s = [xs[rnd.randrange(len(xs))] for _ in xs]
        a = sum(x["y"] - (x["ask"] / 100 + C.fee(x["ask"] / 100)) for x in s)
        b = sum(x["ask"] / 100 + C.fee(x["ask"] / 100) for x in s)
        sims.append(a / b)
    sims.sort()
    return {"n": len(xs), "win": sum(x["y"] for x in xs) / len(xs), "roi": pl / st, "ev": pl / len(xs),
            "lo": sims[20], "hi": sims[379], "dd": dd, "losses": sum(1 - x["y"] for x in xs)}


def fmt(m):
    if not m:
        return "none"
    return (f"{m['n']} bets, win {m['win']:.1%}, ROI {m['roi']:+.2%} [{m['lo']:+.1%} to {m['hi']:+.1%}], "
            f"EV {100 * m['ev']:+.2f}c/contract, losses {m['losses']}, max drop {m['dd']:.1f} bet units")


def main(path):
    rows = C.load(path)
    early = lambda x: x["end"] < C.SPLIT
    late = lambda x: x["end"] >= C.SPLIT
    L = ["# Candidate: late near-certain favorites (buy YES 94-99c in the last 1-6h)", "",
         f"Clean market sample ({len(rows)} markets). Bet at the ask with the 7% taker fee; spread 2c or less, quote "
         "under 1h old, 100+ contracts traded in the 8 days before the snapshot. Early = ended before 2026-04-01.", ""]
    base = [p for p in map(pick, rows) if p]
    nonsport = [x for x in base if x["r"]["category"] != "Sports"]
    L += ["## Headline", "", "| set | all categories | without sports |", "|---|---|---|"]
    for lab, f in (("early", early), ("late", late)):
        L.append(f"| {lab} | {fmt(metrics([x for x in base if f(x)]))} | {fmt(metrics([x for x in nonsport if f(x)]))} |")
    L += ["", "## By category (late set first, then early)", "", "| category | late | early |", "|---|---|---|"]
    by = collections.defaultdict(list)
    for x in base:
        by[x["r"]["category"]].append(x)
    for c, xs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        L.append(f"| {c} | {fmt(metrics([x for x in xs if late(x)]))} | {fmt(metrics([x for x in xs if early(x)]))} |")
    L += ["", "## By price (without sports)", "", "| YES price | late | early |", "|---|---|---|"]
    for lo, hi in ((94, 96), (96, 97), (97, 98), (98, 99)):
        xs = [x for x in nonsport if lo <= x["mid"] < hi]
        L.append(f"| {lo}-{hi}c | {fmt(metrics([x for x in xs if late(x)]))} | {fmt(metrics([x for x in xs if early(x)]))} |")
    L += ["", "## By hours before the end (without sports)", "", "| snapshot | late | early |", "|---|---|---|"]
    for lead in (6, 3, 1):
        xs = [x for x in nonsport if x["lead"] == lead]
        L.append(f"| {lead}h | {fmt(metrics([x for x in xs if late(x)]))} | {fmt(metrics([x for x in xs if early(x)]))} |")
    L += ["", "## Robustness (without sports, late set)", "", "| variation | result |", "|---|---|"]
    for lab, kw in (("no volume filter", {"min_vol": 0}), ("volume 1000+", {"min_vol": 1000}),
                    ("spread up to 4c", {"max_spread": 4}), ("quote up to 3h old", {"max_age": 3}),
                    ("90-94c instead", {"lo": 90, "hi": 94}), ("99-100c", {"lo": 99, "hi": 100})):
        xs = [p for p in (pick(r, **kw) for r in rows) if p and p["r"]["category"] != "Sports" and late(p)]
        L.append(f"| {lab} | {fmt(metrics(xs))} |")
    # month by month, without sports
    L += ["", "## Month by month (without sports, both sets)", "", "| month | result |", "|---|---|"]
    import datetime as dt
    bym = collections.defaultdict(list)
    for x in nonsport:
        bym[dt.datetime.fromtimestamp(x["end"], dt.timezone.utc).strftime("%Y-%m")].append(x)
    for mth in sorted(bym):
        L.append(f"| {mth} | {fmt(metrics(bym[mth]))} |")
    open(os.path.join(HERE, "data", "research", "late_favorites.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main(sys.argv[1])
