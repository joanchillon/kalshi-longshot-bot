"""Would selling weather picks early, when OUR OWN station readings say the pick is lost,
beat holding? Runs on GitHub Actions (needs the Iowa State ASOS archive).

Our certainty: from hourly station readings we know the high (or low) so far today.
How much more it can still move after each local hour is learned from the stations'
own history (first half of the period), then applied to the picks in the second half too.
When the chance our NO loses reaches 75%, 85% or 95%, we sell NO at the bid then.
Writes data/sell_test.md.
"""
import csv, datetime as dt, io, os, sys, time, collections
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import edges
import engine as kb

import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.dirname(_o.path.dirname(_o.path.abspath(__file__))))); import endpoints
B = endpoints.EXTERNAL + "/trade-api/v2"
S = requests.Session()
START = os.environ.get("SELL_FROM", "2026-04-01")
THRESHOLDS = (0.75, 0.85, 0.95)


def get(path, params=None):
    for i in range(8):
        try:
            r = S.get(B + path, params=params, timeout=30)
        except Exception:
            time.sleep(1 + i); continue
        if r.status_code == 429:
            time.sleep(1 + i); continue
        return r.json() if r.status_code == 200 else {}
    return {}


def picks():
    """Weather picks the current rules would make (filled), last year."""
    rows = []
    for f, lo, hi in (("data/backtest_picks_trades_rules.csv", 2, 4.99),
                      ("data/backtest_picks_trades_spread3_rules.csv", 30, 70),
                      ("data/backtest_picks_trades_spread4_rules.csv", 70.01, 80)):
        for x in csv.DictReader(open(f)):
            if x["type"] != "weather" or not x["series"].startswith(("KXHIGH", "KXLOW")):
                continue
            y = float(x["yes_mid"])
            if not (lo <= y <= hi) or x["f0_touch"] == "" or float(x["spread"] or 0) > 3:
                continue
            if x["entry"][:10] < START:
                continue
            if lo == 2 and float(x["vol24"] or 0) >= 2000:
                continue
            if lo == 2 and float(x["hours_left"] or 0) < 6:
                continue
            x["band"] = "tail" if lo == 2 else "middle"
            rows.append(x)
    seen, out = set(), []
    for x in rows:
        if x["ticker"] not in seen:
            seen.add(x["ticker"]); out.append(x)
    return out


def asos(icao, d0, d1):
    """Hourly-ish temperatures (UTC time, F) for one station."""
    sid = icao[1:] if icao.startswith("K") else icao
    url = ("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?"
           f"station={sid}&data=tmpf&year1={d0.year}&month1={d0.month}&day1={d0.day}"
           f"&year2={d1.year}&month2={d1.month}&day2={d1.day}&tz=Etc/UTC&format=onlycomma"
           "&latlon=no&missing=M&trace=T&report_type=3&report_type=4")
    txt = ""
    for i in range(8):                     # the archive rate limits: wait and retry until data comes
        try:
            r = requests.get(url, timeout=180)
            txt = r.text if r.status_code == 200 else ""
        except Exception:
            txt = ""
        if txt.count("\n") > 100:
            break
        time.sleep(20 * (i + 1))
    time.sleep(5)
    out = []
    for r in csv.DictReader(io.StringIO(txt)):
        try:
            out.append((dt.datetime.strptime(r["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc),
                        float(r["tmpf"])))
        except (ValueError, KeyError):
            pass
    return out


def days(obs, off):
    """{local standard date: [(local hour, temp)]}"""
    d = collections.defaultdict(list)
    for t, v in obs:
        lt = t + dt.timedelta(hours=off)
        d[lt.date()].append((lt.hour + lt.minute / 60, v))
    return d


def main():
    B_ = picks()
    print(len(B_), "weather picks")
    cities = {}
    for x in B_:
        c = edges.city_of(x["series"])
        st = edges.station_for(x["series"])
        if c in edges.STATION_ICAO and st:
            cities[c] = (edges.STATION_ICAO[c], edges._std_offset_hours(st[2]))
    d0 = dt.date.fromisoformat(START) - dt.timedelta(days=200)
    d1 = dt.date.today()
    obs = {}
    for c, (icao, off) in cities.items():
        obs[c] = days(asos(icao, d0, d1), off)
        print(c, icao, len(obs[c]), "days", flush=True)
    missing = [c for c in obs if not obs[c]]
    if missing:
        print("NO STATION DATA for", missing, flush=True)
    # learn how far the high can still rise (low still fall) after each local hour, before START
    rise = collections.defaultdict(collections.Counter)
    fall = collections.defaultdict(collections.Counter)
    for c, dd in obs.items():
        for day, pts in dd.items():
            if day >= dt.date.fromisoformat(START) or len(pts) < 18:
                continue
            pts.sort()
            hi, lo = round(max(v for _, v in pts)), round(min(v for _, v in pts))
            for h in range(24):
                sofar = [v for t, v in pts if t <= h + 0.99]
                if sofar:
                    rise[h][hi - round(max(sofar))] += 1
                    fall[h][round(min(sofar)) - lo] += 1

    def p_yes(m, kind, so_far, h):
        """Chance the final high/low makes this market YES, given the extreme so far."""
        dist = (rise if kind == "high" else fall)[h]
        n = sum(dist.values())
        if not n:
            return None
        p = 0
        for d, k in dist.items():
            f = so_far + d if kind == "high" else so_far - d
            st = m.get("strike_type")
            fl, cp = m.get("floor_strike"), m.get("cap_strike")
            if st == "between":
                ok = fl <= f <= cp
            elif st == "greater":
                ok = f > fl
            elif st == "less":
                ok = f < cp
            else:
                return None
            p += k * ok
        return p / n

    def one(x):
        t = x["ticker"]; s = t.split("-")[0]
        m = get(f"/markets/{t}").get("market") or get(f"/historical/markets/{t}").get("market") or {}
        if not m:
            return None
        e = dt.datetime.fromisoformat(x["entry"].replace("Z", "+00:00"))
        fill = e + dt.timedelta(hours=float(x["f0_touch"]))
        close = dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
        p = {"start_ts": int(fill.timestamp()), "end_ts": int(close.timestamp()), "period_interval": 60}
        cs = get(f"/series/{s}/markets/{t}/candlesticks", p).get("candlesticks") or \
            get(f"/historical/markets/{t}/candlesticks", p).get("candlesticks") or []
        return x, m, cs

    with ThreadPoolExecutor(8) as ex:
        got = [g for g in ex.map(one, B_) if g]
    print(len(got), "with prices", flush=True)

    res = collections.defaultdict(lambda: collections.defaultdict(float))
    for x, m, cs in got:
        c = edges.city_of(x["series"])
        if c not in cities:
            continue
        off = cities[c][1]
        kind = "high" if x["series"].startswith("KXHIGH") else "low"
        day = kb.ticker_date(x["ticker"])
        pts = sorted(obs[c].get(day, []))
        cost = float(x["no_price"]) + float(x["fee"])
        hold = (100 if x["result"] == "no" else 0) - cost
        half = "first" if x["entry"][:10] < "2026-08-01" else "second"
        sold = {}
        for cnd in cs:
            ts = dt.datetime.fromtimestamp(cnd["end_period_ts"], dt.timezone.utc)
            lt = ts + dt.timedelta(hours=off)
            if lt.date() != day:
                continue
            sofar = [v for tt, v in pts if tt <= lt.hour + lt.minute / 60]
            if not sofar:
                continue
            ext = round(max(sofar)) if kind == "high" else round(min(sofar))
            py = p_yes(m, kind, ext, lt.hour)
            if py is None:
                continue
            ya = (cnd.get("yes_ask") or {}).get("close_dollars") or (cnd.get("yes_ask") or {}).get("close")
            if ya in (None, ""):
                continue
            ya = float(ya); ya = ya * 100 if ya <= 1.5 else ya
            bid = max(0.0, 100 - ya)
            for th in THRESHOLDS:
                if th not in sold and py >= th:
                    fee = 0.07 * (bid / 100) * (1 - bid / 100) * 100
                    sold[th] = bid - fee - cost
        for key in (("all", half), (x["band"], half), ("all", "both"), (x["band"], "both")):
            r = res[key]
            r["n"] += 1; r["cost"] += cost; r["hold"] += hold
            for th in THRESHOLDS:
                v = sold.get(th, hold)
                r[f"s{th}"] += v
                if th in sold:
                    r[f"n{th}"] += 1
                    r[f"w{th}"] += (x["result"] == "no")     # sold a pick that would have won
    have = sorted(c for c in obs if obs[c])
    lines = ["# Selling weather picks when our own readings say they are lost", "",
             f"Stations with readings: {len(have)} of {len(obs)} ({', '.join(have)}). Picks in cities without readings are held.", "",
             f"Picks from {START} (current rules, filled), high and low temperature markets. "
             "Profit per $1 staked. 'sold' = picks sold at that certainty, 'wrongly' = sold but would have won.", "",
             "| Picks | Half | Count | Hold | Sell at 75% | Sell at 85% | Sell at 95% |", "|---|---|---|---|---|---|---|"]
    for key in sorted(res):
        r = res[key]
        cells = [f"{r['hold'] / r['cost']:+.2%}"]
        for th in THRESHOLDS:
            cells.append(f"{r[f's{th}'] / r['cost']:+.2%} (sold {int(r[f'n{th}'])}, wrongly {int(r[f'w{th}'])})")
        lines.append(f"| {key[0]} | {key[1]} | {int(r['n'])} | " + " | ".join(cells) + " |")
    open("data/sell_test.md", "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
