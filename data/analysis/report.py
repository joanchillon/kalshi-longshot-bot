"""Standard backtest report: the same numbers every time, from the backtest's pick files.

    python data/analysis/report.py [last_year.csv] [year_before.csv]

Defaults: data/backtest_picks_trades.csv and data/backtest_picks_oos365_trades.csv.
Writes data/research/report.md.

What it does
* Applies today's live rules that the replay itself doesn't (see REBUILT), and lists the
  live checks that can't be rebuilt from history (NOT_REBUILT).
* Three fill scenarios for every number, from the real trade tape at our price:
    optimistic:   any trade at our price fills the whole order
    realistic:    traded through = full fill; touched only = the live fill share
                  (data/research/fill_calibration.json); no trade = no fill
    conservative: only orders the tape traded through
* Periods: first and second half of the last year (split at the median pick date) and the
  year before, which is the only one never used to pick the split.
* Flat $1 per pick, so categories compare fairly. Bankroll limits are not simulated here.
"""
import csv, json, os, random, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)
import rules  # noqa: E402
import edges  # noqa: E402

SURGE_C = 25                       # engine.BAND_SURGE_6H_C
ROSE_SINCE_OPEN_C = 3              # engine.ROSE_SINCE_OPEN_C
MAX_RECENT_MOVE, RECENT_MOVE_MIN_C = 0.5, 3   # engine: YES up 50%+ and 3c+ since yesterday
WEATHER_MAX_VOL = 2000             # engine.WEATHER_MAX_VOLUME_24H
REBUILT = ["type price ranges and timing (rules.allows, in the replay)",
           "order price per type (engine.order_price, in the replay)",
           "cheap NO band: skip favorites whose YES rose 25c+ in 6 hours",
           "weather tails: skip 2,000+ contracts a day",
           "sports favorites: skip Dota 2",
           "single stock and election 6-20c tails: test mode, not bought",
           "financial model veto (backtest 'live' column)",
           "series and date vetoes from edges.check(): dropped series, touch markets, crypto ranges "
           "and cheapest crypto, gas midweek, non single stock financial, insider series words",
           "engine checks: recent move since yesterday, rise since open (first candle), news windows; "
           "low volume and low return are applied in the replay"]
NOT_REBUILT = [  # every live veto in edges.check() and engine.find_candidates() not redone here
    "weather: severe warnings, hot tails, same-day reading in play, same-day cutoff, same-day lows, forecast veto",
    "sports tails: sportsbook fair price check (no odds history; sports favorites skip it live too)",
    "stocks: earnings day calendar, same day only, stock model veto (tails are in test mode anyway)",
    "gas: price model veto", "insider risk from market titles and categories (titles not in history)",
    "Polymarket disagreement veto (politics and election tails)",
    "maker fee series (fee type not in history)",
    "auto blocks from live results (category, price band)",
    "order book YES pressure (no order book history)", "real fee type per series (live redoes the return check with it)",
    "live guard pulling orders when YES rises", "weather add-on buys",
    "per city / series / event slot limits and cash limits",
    "one pick per event (the replay keeps only the first pick of each event, so a weather "
    "tail and middle in the same event can't both appear)"]

try:
    CAL = json.load(open(os.path.join(HERE, "data", "research", "fill_calibration.json")))
except Exception:
    CAL = {}


def series_vetoes(x, y):
    """The live vetoes in edges.check() that need only the series, ticker and date (same order
    and same functions as live). The ones needing outside data are in NOT_REBUILT."""
    series, t, tk = x["series"], x["type"], x["ticker"]
    if rules.sports_fav(t, y, series):
        return None                                          # live returns ok right here
    if series.startswith(rules.DROPPED):
        return "dropped_after_backtest"
    threshold = tk.rsplit("-", 1)[-1].startswith("T")
    if rules.mid_no(t, y):
        if rules.is_touch(series, t):
            return "touch_market"
        if t == "crypto" and not threshold:
            return "crypto_not_threshold"
        return None
    if t == "crypto" and y < 8:
        return "volatile_too_cheap"
    if series.startswith(("KXAAAGAS", "KXGAS")):
        try:
            import datetime as dt
            if dt.date.fromisoformat(x["entry"][:10]).weekday() in (1, 2, 3):
                return "gas_midweek"
        except ValueError:
            pass
    if t == "financial" and not edges.single_stock(series):
        return "financial_not_single_stock"
    if rules.is_touch(series, t):
        return "touch_market"
    if t == "crypto" and not threshold:
        return "crypto_not_threshold"
    if edges.insider_risk({"ticker": tk}, series_only=True):  # series words only: no titles in history
        return "insider_risk"
    return None


def touch_share(x):
    k = "weather" if x["type"] == "weather" else "sports" if x["type"] == "sports" else "other"
    c = CAL.get(k, {}).get("touched only") or CAL.get("all", {}).get("touched only") or {}
    return c.get("contracts_filled", 0.5) if c.get("orders", 0) >= 10 else \
        (CAL.get("all", {}).get("touched only") or {}).get("contracts_filled", 0.5)


def num(x, k):
    try:
        return float(x[k])
    except (KeyError, TypeError, ValueError):
        return None


def keep(x):
    if x.get("live") in ("False", "false", "0"):
        return False
    y, t = num(x, "yes_mid"), x["type"]
    if y is None or x.get("result") not in ("yes", "no"):
        return False
    h, d = num(x, "hours_left"), num(x, "days_left")
    if d is None and h is not None:
        d = h / 24                     # older files: days to close not recorded (close >= end)
    if not rules.allows(t, y, h, d, x["series"])[0]:
        return False                   # runs made with rule overrides: keep only today's rules
    if series_vetoes(x, y):
        return False
    weather_mid = t == "weather" and y >= 30
    band_ = weather_mid or rules.cheap_no(t, y, x["series"])
    prev = num(x, "mid_24h_ago")
    if prev and y - prev >= max(prev * MAX_RECENT_MOVE, RECENT_MOVE_MIN_C):
        return False                   # recent_move (yesterday's price from the candles)
    first = num(x, "mid_first")
    if first is not None and y - first > ROSE_SINCE_OPEN_C and not band_:
        return False                   # rose_since_open (first candle, live uses the first 6 hours)
    try:
        import datetime as dt
        when = dt.datetime.fromisoformat(x["entry"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        if edges.in_news_window(t, x["series"], when):
            return False               # weather model update and gas daily update windows
    except ValueError:
        pass
    if t in rules.SHADOW_TAIL_TYPES and y <= 20:
        return False
    if t == "sports" and any(s in x["series"] for s in rules.SPORTS_FAV_SKIP):
        return False
    if rules.cheap_no(t, y, x["series"]) and t != "weather":
        m6 = num(x, "mid_m6h")
        if m6 is not None and y - m6 >= SURGE_C:
            return False
    if t == "weather" and y < 30 and (num(x, "vol24") or 0) >= WEATHER_MAX_VOL:
        return False
    return True


def weight(x, scen):
    """Share of the order that fills in this scenario."""
    through, touch = x.get("f0_through", ""), x.get("f0_touch", "")
    if through != "":
        return 1.0
    if touch != "":
        return {"optimistic": 1.0, "realistic": touch_share(x), "conservative": 0.0}[scen]
    return 0.0


def legs(rows, scen):
    out = []
    for x in rows:
        w = weight(x, scen)
        if w <= 0:
            continue
        cost = (num(x, "no_price") + (num(x, "fee") or 0)) / 100
        win = x["result"] == "no"
        out.append((x, w, w * ((1.0 if win else 0.0) - cost) / cost))   # $w staked
    return out


def stats(rows, scen, boot=400):
    L = legs(rows, scen)
    n = len(rows)
    if not L:
        return {"picks": n, "filled": 0}
    st = sum(w for _, w, _ in L)
    pl = sum(p for _, _, p in L)
    wins = [p / w for _, w, p in L if p > 0]
    losses = [p / w for _, w, p in L if p <= 0]
    eq = peak = dd = 0.0
    streak = longest = 0
    for _, w, p in sorted(L, key=lambda t: t[0]["entry"]):
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        streak = streak + 1 if p <= 0 else 0
        longest = max(longest, streak)
    rnd = random.Random(7)
    sims = []
    for _ in range(boot):
        s = [L[rnd.randrange(len(L))] for _ in L]
        sims.append(sum(p for _, _, p in s) / sum(w for _, w, _ in s))
    sims.sort()
    return {"picks": n, "filled": len(L), "fill_rate": len(L) / n, "staked": st, "profit": pl,
            "per1": pl / st, "lo": sims[int(0.05 * boot)], "hi": sims[int(0.95 * boot) - 1],
            "won": sum(1 for x, _, _ in L if x["result"] == "no") / len(L),
            "avg_win": sum(wins) / len(wins) if wins else 0, "avg_loss": sum(losses) / len(losses) if losses else 0,
            "max_dd": dd, "losing_streak": longest}


def fmt(s):
    if not s.get("filled"):
        return "no fills"
    flag = "" if s["filled"] >= 100 else " (small)"
    return f"{s['per1']:+.1%} [{s['lo']:+.0%} to {s['hi']:+.0%}] {s['filled']}/{s['picks']}{flag}"


def load(path):
    rows = [x for x in csv.DictReader(open(path)) if keep(x)]
    seen, out = set(), []
    for x in sorted(rows, key=lambda r: r["entry"]):
        if x["ticker"] in seen:
            continue
        seen.add(x["ticker"])
        out.append(x)
    return out


def kind(x):
    y = num(x, "yes_mid")
    if x["type"] == "weather":
        return "weather middle" if y >= 30 else "weather tail"
    if x["type"] == "sports" and rules.sports_fav("sports", y, x["series"]):
        return "sports favorite"
    if rules.cheap_no(x["type"], y, x["series"]):
        return f"cheap NO band ({x['type']})"
    return f"{x['type']} tail"


def band(x):
    y = num(x, "yes_mid")
    for lo, hi in ((0, 5), (5, 10), (10, 20), (20, 30), (30, 50), (50, 70), (70, 90), (90, 101)):
        if lo <= y < hi:
            return f"{lo}-{hi}c"


def run_line(pick_file):
    """The backtest summary written next to a pick file says which run made it."""
    md = pick_file.replace("backtest_picks", "backtest").replace(".csv", ".md")
    try:
        for line in open(md):
            if line.startswith("Run:") or line.startswith("# Backtest"):
                last = line.strip()
                if line.startswith("Run:"):
                    return last
        return f"{last} (made before runs were recorded: check it is the run you expect)"
    except Exception:
        return "no summary file found"


def main():
    ly = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "data", "backtest_picks_trades.csv")
    py = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "data", "backtest_picks_oos365_trades.csv")
    LY, PY = load(ly), (load(py) if os.path.exists(py) else [])
    mid = sorted(x["entry"] for x in LY)[len(LY) // 2][:10] if LY else ""
    P = {"First half": [x for x in LY if x["entry"][:10] < mid],
         "Second half": [x for x in LY if x["entry"][:10] >= mid], "Year before": PY}
    S = ("realistic", "conservative", "optimistic")
    md = ["# Backtest report", "",
          f"Files: `{os.path.basename(ly)}`, `{os.path.basename(py)}`. Last year split at {mid}.",
          *[f"* `{os.path.basename(f)}`: {run_line(f)}" for f in (ly, py)],
          "Each cell: profit per $1 [90% range] filled picks / picks. Flat $1 per pick.",
          f"Realistic fill share when the tape only touched our price: {json.dumps({k: v.get('touched only', {}).get('contracts_filled') for k, v in CAL.items()})}.",
          ""]
    for scen in S:
        md += [f"## {scen.capitalize()} fills", "", "| | " + " | ".join(P) + " |", "|---|" + "---|" * len(P)]
        md.append("| **All** | " + " | ".join(fmt(stats(v, scen)) for v in P.values()) + " |")
        for k in sorted({kind(x) for v in P.values() for x in v}):
            md.append(f"| {k} | " + " | ".join(fmt(stats([x for x in v if kind(x) == k], scen)) for v in P.values()) + " |")
        md.append("")
    md += ["## Risk (realistic fills)", "", "| | " + " | ".join(P) + " |", "|---|" + "---|" * len(P)]
    R = {k: stats(v, "realistic") for k, v in P.items()}
    for label, key, f in (("fill rate", "fill_rate", "{:.0%}"), ("NO won", "won", "{:.0%}"),
                          ("avg win per $1", "avg_win", "{:+.0%}"), ("avg loss per $1", "avg_loss", "{:+.0%}"),
                          ("worst drop ($ on $1 picks)", "max_dd", "${:.1f}"), ("longest losing streak", "losing_streak", "{}")):
        md.append(f"| {label} | " + " | ".join(f.format(r[key]) if key in r else "" for r in R.values()) + " |")
    md += ["", "## By price band (realistic)", "", "| | " + " | ".join(P) + " |", "|---|" + "---|" * len(P)]
    for b in sorted({band(x) for v in P.values() for x in v}, key=lambda s: float(s.split("-")[0])):
        md.append(f"| {b} | " + " | ".join(fmt(stats([x for x in v if band(x) == b], "realistic")) for v in P.values()) + " |")
    md += ["", "## Month by month (realistic)", "", "| month | result |", "|---|---|"]
    by = defaultdict(list)
    for x in PY + LY:
        by[x["entry"][:7]].append(x)
    for mo in sorted(by):
        md.append(f"| {mo} | {fmt(stats(by[mo], 'realistic', boot=200))} |")
    md += ["", "## Live checks rebuilt here", ""] + [f"* {r}" for r in REBUILT]
    md += ["", "## Live checks NOT rebuilt (history doesn't have them)", ""] + [f"* {r}" for r in NOT_REBUILT]
    os.makedirs(os.path.join(HERE, "data", "research"), exist_ok=True)
    open(os.path.join(HERE, "data", "research", "report.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
