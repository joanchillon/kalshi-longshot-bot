"""Clean data (bt-v2) check: do station forecasts (GFS MOS, NAM MOS, HRRR, made the day before)
tell weather tails and middles apart?

    python data/analysis/mos_gap.py        (offline: uses data/research/{mos,hrrr,asos})

For every weather pick the live rules allow in the clean trade checked files, build a forecast
for that day's high or low (average of the models available), turn it into a chance for the
market's bracket with a normal spread fitted ONLY on the first half, and compare that chance with
the market price. Gap = market YES price minus model chance (points). Profit per $1 on realistic
fills (report.py), first half / second half / year before. Only the first half may be used to pick
a rule; a rule counts only if it also holds in the second half and the year before.
Writes data/research/mos_gap.md."""
import collections, csv, datetime as dt, math, os, re, statistics, sys

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "data", "analysis"))
import report  # noqa: E402

R = os.path.join(HERE, "data", "research")
MON = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}


def cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def tdate(ticker):
    m = re.search(r"-(\d\d)([A-Z]{3})(\d\d)", ticker)
    return dt.date(2000 + int(m.group(1)), MON[m.group(2)], int(m.group(3))) if m else None


def city(series):
    m = re.match(r"^KX(HIGH|LOW)T?([A-Z]+)$", series)
    return (m.group(1), m.group(2)) if m else (None, None)


# ---- forecasts and actuals
st2city = {}
actual = {}
for x in csv.DictReader(open(f"{R}/asos/asos_daily.csv")):
    st2city[x["station"]] = x["city"]
    try:
        actual[(x["city"], x["date"])] = (float(x["high_f"]), float(x["low_f"]))
    except ValueError:
        pass
fc = collections.defaultdict(dict)           # (city, date) -> {model: (hi, lo)}
for x in csv.DictReader(open(f"{R}/mos/mos_daily.csv")):
    c = st2city.get(x["station"])
    if not c:
        continue
    try:
        fc[(c, x["date"])][x["model"]] = (float(x["max_f"]) if x["max_f"] else None,
                                          float(x["min_f"]) if x["min_f"] else None)
    except ValueError:
        pass
for x in csv.DictReader(open(f"{R}/hrrr/hrrr_daily.csv")):
    try:
        fc[(x["city"], x["date"])]["HRRR"] = (float(x["hrrr_high_f"]) if x["hrrr_high_f"] else None,
                                              float(x["hrrr_low_f"]) if x["hrrr_low_f"] else None)
    except ValueError:
        pass


def forecast(c, day, kind):
    vals = [v[0 if kind == "HIGH" else 1] for v in fc.get((c, day.isoformat()), {}).values()]
    vals = [v for v in vals if v is not None]
    return (sum(vals) / len(vals), len(vals)) if vals else (None, 0)


# ---- bracket bounds (B centers per event tell which way a T market points)
EV = collections.defaultdict(set)
FILES = [os.path.join(HERE, "data", f) for f in ("backtest_picks_trades.csv", "backtest_picks_oos365_trades.csv")]
for f in FILES:
    for x in csv.DictReader(open(f)):
        m = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"])
        if m:
            EV[x["event"]].add(float(m.group(1)))


def bounds(x):
    """Continuous range of the reported whole-degree value that settles YES."""
    m = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"])
    if m:
        c = float(m.group(1))
        return c - 1.0, c + 1.0                       # e.g. B84.5 = 84 or 85 -> 83.5 to 85.5
    t = re.search(r"-T(-?\d+(?:\.\d+)?)$", x["ticker"])
    if t and EV.get(x["event"]):
        v = float(t.group(1))
        if v < min(EV[x["event"]]):
            return -999, v - 0.5                      # bottom bracket: below v
        if v > max(EV[x["event"]]):
            return v + 0.5, 999                       # top bracket: above v
    return None


def chance(lo, hi, mean, sigma):
    return cdf((hi - mean) / sigma) - cdf((lo - mean) / sigma)


# ---- picks
LY = report.load(FILES[0])
PY = report.load(FILES[1])
mid = sorted(x["entry"] for x in LY)[len(LY) // 2][:10]
periods = {"first half": [x for x in LY if x["entry"][:10] < mid],
           "second half": [x for x in LY if x["entry"][:10] >= mid], "year before": PY}

usable = {}
for name, rows in periods.items():
    out = []
    for x in rows:
        if x["type"] != "weather":
            continue
        kind, c = city(x["series"])
        day = tdate(x["ticker"])
        if not kind or not day:
            continue
        entry = dt.datetime.fromisoformat(x["entry"].replace("Z", "+00:00"))
        if entry.tzinfo is None:
            entry = entry.replace(tzinfo=dt.timezone.utc)
        run = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(16), dt.timezone.utc)
        if entry < run:
            continue                                   # day-before 12Z forecasts not out yet: no peeking
        b = bounds(x)
        mean, n = forecast(c, day, kind)
        if not b or mean is None:
            continue
        x["_kind"], x["_city"], x["_day"], x["_b"], x["_mean"], x["_n"] = kind, c, day, b, mean, n
        out.append(x)
    usable[name] = out

# spread of forecast error, first half only, per high/low
sig = {}
for kind in ("HIGH", "LOW"):
    errs = []
    seen = set()
    for x in usable["first half"]:
        key = (x["_city"], x["_day"], kind)
        if x["_kind"] != kind or key in seen:
            continue
        seen.add(key)
        a = actual.get((x["_city"], x["_day"].isoformat()))
        if a:
            errs.append((a[0] if kind == "HIGH" else a[1]) - x["_mean"])
    sig[kind] = (statistics.pstdev(errs) if len(errs) > 30 else 3.5, statistics.mean(errs) if errs else 0, len(errs))

for rows in usable.values():
    for x in rows:
        s, bias, _ = sig[x["_kind"]]
        lo, hi = x["_b"]
        x["_p"] = 100 * chance(lo, hi, x["_mean"] + bias, s)
        x["_gap"] = float(x["yes_mid"]) - x["_p"]


if __name__ == "__main__":
    def cell(rows):
        s = report.stats(rows, "realistic")
        return report.fmt(s)


    def table(title, groups):
        out = [f"### {title}", "", "| | first half | second half | year before |", "|---|---|---|---|"]
        for label, f in groups:
            out.append(f"| {label} | " + " | ".join(cell([x for x in usable[p] if f(x)]) for p in periods) + " |")
        return out + [""]


    tail = lambda x: float(x["yes_mid"]) < 30
    midb = lambda x: float(x["yes_mid"]) >= 30
    GAPS = [("model under 0.5% (market well above model)", lambda x: x["_p"] < 0.5),
            ("model 0.5 to 2%", lambda x: 0.5 <= x["_p"] < 2),
            ("model 2 to 5%", lambda x: 2 <= x["_p"] < 5),
            ("model 5%+ (market at or under model)", lambda x: x["_p"] >= 5)]
    MGAPS = [("gap under 0 (market under model)", lambda x: x["_gap"] < 0),
             ("gap 0 to 15", lambda x: 0 <= x["_gap"] < 15),
             ("gap 15 to 30", lambda x: 15 <= x["_gap"] < 30),
             ("gap 30+ (market far over model)", lambda x: x["_gap"] >= 30)]

    lines = ["# Weather picks vs station forecasts (clean bt-v2 data, realistic fills)", "",
             f"Files: {', '.join(os.path.basename(f) for f in FILES)}. Last year split at {mid}. "
             "Forecast = average of GFS MOS, NAM MOS and HRRR from the day before (12Z runs), used only for "
             "picks entered after 16Z the day before. Spread and bias fitted on the first half only: " +
             ", ".join(f"{k.lower()} sd {v[0]:.2f}F bias {v[1]:+.2f}F ({v[2]} days)" for k, v in sig.items()) + ".",
             "Each cell: profit per $1 [90% range] filled picks / picks. Picks with a forecast: " +
             ", ".join(f"{k} {len(v)}" for k, v in usable.items()) + ".", ""]
    for kind in ("HIGH", "LOW"):
        lines += table(f"Tails (YES 2 to 4.5c), {kind.lower()}s, by model chance of YES",
                       [("all", lambda x, k=kind: tail(x) and x["_kind"] == k)] +
                       [(l, lambda x, f=f, k=kind: tail(x) and x["_kind"] == k and f(x)) for l, f in GAPS])
        lines += table(f"Middles (YES 30 to 80c), {kind.lower()}s, by gap",
                       [("all", lambda x, k=kind: midb(x) and x["_kind"] == k)] +
                       [(l, lambda x, f=f, k=kind: midb(x) and x["_kind"] == k and f(x)) for l, f in MGAPS])
    lines += table("Tails by number of models agreeing",
                   [(f"{n} model(s)", lambda x, n=n: tail(x) and x["_n"] == n) for n in (1, 2, 3)])
    lines += table("Tails by distance from forecast to the bracket edge (F)",
                   [(lab, lambda x, a=a, b=b: tail(x) and a <= min(abs(x["_mean"] - v) for v in x["_b"] if abs(v) < 900) < b)
                    for lab, a, b in (("under 3F", 0, 3), ("3 to 6F", 3, 6), ("6 to 10F", 6, 10), ("10F+", 10, 999))])
    open(os.path.join(R, "mos_gap.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
