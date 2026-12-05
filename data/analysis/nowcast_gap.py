"""Clean data (bt-v2): does what the station has ALREADY reported today tell weather tails apart?

    python data/analysis/nowcast_gap.py        (offline: data/research/asos + the clean pick files)

Most weather picks are entered on the day itself, when the market already sees today's readings, so a
day-before forecast is stale (see mos_gap.md). Here, at each pick's entry hour we take the station's
high (or low) so far today and estimate the chance of YES from how much the high still rises (low
still falls) after that local hour, using the station's own history from the FIRST HALF only:
    P(final in bracket) with final = max(so_far, so_far + further rise)     (highs)
Gap = market YES minus that chance. Profit per $1 on realistic fills (report.py).
Writes data/research/nowcast_gap.md."""
import bisect, collections, csv, datetime as dt, gzip, os, re, sys

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "data", "analysis"))
import report  # noqa: E402
import mos_gap as M  # noqa: E402  (pick periods, bracket bounds, ticker dates)

R = os.path.join(HERE, "data", "research")
UTC_OFF = {**{c: -5 for c in "ATL BOS DC EWR MIA NY PHIL TTN".split()},
           **{c: -6 for c in "AUS CHI DAL HOU MIN NOLA OKC SATX".split()},
           **{c: -7 for c in "DEN PHX".split()}, **{c: -8 for c in "LAX LV SAN SEA SFO".split()}}

so_far = {}                                    # (city, date, hour) -> (high so far, low so far)
for x in csv.DictReader(gzip.open(f"{R}/asos/asos_hourly.csv.gz", "rt")):
    try:
        so_far[(x["city"], x["date"], int(x["hour"]))] = (float(x["high_so_far_f"]), float(x["low_so_far_f"]))
    except ValueError:
        pass


def reading(c, day, hour):
    """Latest high/low so far at or before this local hour."""
    for h in range(hour, -1, -1):
        v = so_far.get((c, day, h))
        if v:
            return v, h
    return None, None


# further rise / fall after each local hour, from the first half's days only
cut = M.mid
rise = collections.defaultdict(list)           # (city, kind, hour) -> sorted list of further change
for (c, day, h), (hi, lo) in so_far.items():
    if day >= cut:
        continue
    a = M.actual.get((c, day))
    if not a:
        continue
    rise[(c, "HIGH", h)].append(a[0] - hi)
    rise[(c, "LOW", h)].append(lo - a[1])
for k in rise:
    rise[k].sort()


def p_yes(kind, c, h, now_val, lo, hi):
    """Chance the final value lands in [lo, hi] given the value so far and the history of further moves."""
    xs = rise.get((c, kind, h))
    if not xs or len(xs) < 40:
        return None
    n = len(xs)
    if kind == "HIGH":                          # final = now + d, d >= 0
        need_lo, need_hi = lo - now_val, hi - now_val
    else:                                       # final low = now - d
        need_lo, need_hi = now_val - hi, now_val - lo
    if need_hi < 0:
        return 0.0                              # already past every YES value
    a = bisect.bisect_left(xs, max(need_lo, -1e9))
    b = bisect.bisect_right(xs, need_hi)
    # smooth: never claim certainty from a finite history
    return max(0.0, min(1.0, (b - a + 0.5) / (n + 1)))


rows_by = {}
for name, rows in M.usable.items():
    out = []
    for x in rows:
        c, day = x["_city"], x["_day"]
        if c not in UTC_OFF:
            continue
        entry = dt.datetime.fromisoformat(x["entry"].replace("Z", "+00:00"))
        if entry.tzinfo is None:
            entry = entry.replace(tzinfo=dt.timezone.utc)
        local = entry + dt.timedelta(hours=UTC_OFF[c])
        if local.date() != day:
            continue                            # entered before the day began: nothing reported yet
        hour = local.hour - 1                   # last complete local hour
        if hour < 0:
            continue
        v, h = reading(c, day.isoformat(), hour)
        if not v:
            continue
        now_val = v[0] if x["_kind"] == "HIGH" else v[1]
        lo, hi = x["_b"]
        p = p_yes(x["_kind"], c, h, now_val, lo, hi)
        if p is None:
            continue
        x["_np"], x["_ngap"], x["_hour"] = 100 * p, float(x["yes_mid"]) - 100 * p, h
        out.append(x)
    rows_by[name] = out

periods = list(rows_by)


def cell(rows):
    return report.fmt(report.stats(rows, "realistic"))


def table(title, groups):
    out = [f"### {title}", "", "| | first half | second half | year before |", "|---|---|---|---|"]
    for label, f in groups:
        out.append(f"| {label} | " + " | ".join(cell([x for x in rows_by[p] if f(x)]) for p in periods) + " |")
    return out + [""]


tail = lambda x: float(x["yes_mid"]) < 30
midb = lambda x: float(x["yes_mid"]) >= 30
TB = [("chance under 1% (market above)", lambda x: x["_np"] < 1), ("1 to 3%", lambda x: 1 <= x["_np"] < 3),
      ("3 to 6%", lambda x: 3 <= x["_np"] < 6), ("6%+ (market at or under)", lambda x: x["_np"] >= 6)]
MB = [("gap under 0", lambda x: x["_ngap"] < 0), ("gap 0 to 15", lambda x: 0 <= x["_ngap"] < 15),
      ("gap 15 to 30", lambda x: 15 <= x["_ngap"] < 30), ("gap 30+", lambda x: x["_ngap"] >= 30)]
lines = ["# Same-day picks vs what the station already reported (clean bt-v2, realistic fills)", "",
         f"Further rise/fall after each local hour learned from the first half (before {cut}) only. "
         "Only picks entered on the market's own day. Picks: " +
         ", ".join(f"{k} {len(v)}" for k, v in rows_by.items()) + ".", ""]
for kind in ("HIGH", "LOW"):
    lines += table(f"Tails, {kind.lower()}s, by chance of YES from today's readings",
                   [("all", lambda x, k=kind: tail(x) and x["_kind"] == k)] +
                   [(l, lambda x, f=f, k=kind: tail(x) and x["_kind"] == k and f(x)) for l, f in TB])
    lines += table(f"Middles, {kind.lower()}s, by gap (market minus chance)",
                   [("all", lambda x, k=kind: midb(x) and x["_kind"] == k)] +
                   [(l, lambda x, f=f, k=kind: midb(x) and x["_kind"] == k and f(x)) for l, f in MB])
open(os.path.join(R, "nowcast_gap.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
