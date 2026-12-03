"""Football derbies on Kapp: in big rivalry games, does backing the favorite, the underdog
or the draw pay, compared with all other games? Prices are the ask (what you'd pay) about
3 hours before the market closes, i.e. around kickoff. Writes data/forecast_test.md."""
import collections, datetime as dt, os, time
from concurrent.futures import ThreadPoolExecutor
import requests

import sys as _s, os as _o; _s.path.insert(0, _o.path.dirname(_o.path.dirname(_o.path.dirname(_o.path.abspath(__file__))))); import endpoints
B = endpoints.EXTERNAL + "/trade-api/v2"
S = requests.Session()
SERIES = ("KXLALIGAGAME", "KXEPLGAME", "KXSERIEAGAME", "KXBUNDESLIGAGAME", "KXLIGUE1GAME", "KXUCLGAME")
DERBIES = {frozenset(p) for p in [
    ("BAR", "RMA"), ("RMA", "ATM"), ("BAR", "ESP"), ("SEV", "RBB"), ("ATH", "RSO"), ("VCF", "VIL"),
    ("RCC", "DEP"), ("BAR", "ATM"),
    ("MUN", "MCI"), ("LFC", "EVE"), ("ARS", "TOT"), ("ARS", "CFC"), ("CFC", "TOT"), ("LFC", "MUN"),
    ("NEW", "SUN"), ("CRY", "BRI"), ("LFC", "MCI"), ("ARS", "MUN"),
    ("BMU", "BVB"), ("BVB", "SCH"), ("HSV", "SVW"), ("KOE", "BMG"),
    ("INT", "ACM"), ("ROM", "LAZ"), ("JUV", "TOR"), ("JUV", "INT"), ("JUV", "ACM"), ("NAP", "ROM"),
    ("PSG", "OLM"), ("OL", "OLM"), ("NIC", "ASM"), ("LIL", "RCL"), ("OL", "PSG")]}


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


def paged(path, params):
    out, c = [], None
    while True:
        p = dict(params, limit=1000)
        if c:
            p["cursor"] = c
        d = get(path, p)
        out += d.get("markets", [])
        c = d.get("cursor")
        if not c:
            return out


def ask(m):
    t, s = m["ticker"], m["ticker"].split("-")[0]
    end = int(dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")).timestamp())
    p = {"start_ts": end - 86400 * 2, "end_ts": end - 3 * 3600, "period_interval": 60}
    for path in (f"/series/{s}/markets/{t}/candlesticks", f"/historical/markets/{t}/candlesticks"):
        cs = get(path, p).get("candlesticks") or []
        for c in reversed(cs):
            a, b = c.get("yes_ask") or {}, c.get("yes_bid") or {}
            va = a.get("close_dollars") or a.get("close")
            vb = b.get("close_dollars") or b.get("close")
            if va not in (None, "") and vb not in (None, ""):
                va, vb = float(va), float(vb)
                va, vb = (va / 100 if va > 1.5 else va), (vb / 100 if vb > 1.5 else vb)
                if 0 < va < 1:
                    return t, va, vb, m["result"]
    return None


events = collections.defaultdict(list)
for s in SERIES:
    for m in paged("/markets", {"series_ticker": s, "status": "settled"}) + paged("/historical/markets", {"series_ticker": s}):
        if m.get("result") in ("yes", "no"):
            events[m["event_ticker"]].append(m)
games = {e: ms for e, ms in events.items() if len({m["ticker"] for m in ms}) == 3}
print(len(games), "games with home, away and draw markets")


def teams(ms):
    return frozenset(m["ticker"].rsplit("-", 1)[1] for m in ms if not m["ticker"].endswith("-TIE"))


todo = [m for ms in games.values() for m in {x["ticker"]: x for x in ms}.values()]
with ThreadPoolExecutor(6) as ex:
    priced = {r[0]: r for r in ex.map(ask, todo) if r}
rows = []                                          # (event, is_derby, outcome kind, ask, bid, won)
for e, ms in games.items():
    ms = list({m["ticker"]: m for m in ms}.values())
    p = [priced.get(m["ticker"]) for m in ms]
    if not all(p):
        continue
    derby = teams(ms) in DERBIES
    team = sorted([x for x in p if not x[0].endswith("-TIE")], key=lambda x: -x[1])
    tie = next(x for x in p if x[0].endswith("-TIE"))
    for kind, x in (("favorite", team[0]), ("underdog", team[1]), ("draw", tie)):
        rows.append((e, derby, kind, x[1], x[2], x[3] == "yes"))

lines = ["# Football derbies vs all other games (Kapp, buy at the ask about 3h before close)", ""]


def roi(b, side):
    if not b:
        return "-"
    if side == "YES":
        cost = sum(r[3] for r in b); won = sum(r[5] for r in b)
    else:                                             # buy NO = 1 - YES bid
        cost = sum(1 - r[4] for r in b); won = sum(not r[5] for r in b)
    return f"{(won - cost) / cost:+.1%} ({len(b)} games, wins {won / len(b):.0%})"


n_derby = len({r[0] for r in rows if r[1]})
lines += [f"Derby games found: {n_derby}. Other games: {len({r[0] for r in rows if not r[1]})}.", "",
          "| Pick | Derbies | All other games |", "|---|---|---|"]
for kind in ("favorite", "underdog", "draw"):
    for side in ("YES", "NO"):
        d = [r for r in rows if r[1] and r[2] == kind]
        o = [r for r in rows if not r[1] and r[2] == kind]
        lines.append(f"| {'Back' if side == 'YES' else 'Pick against'} the {kind} | {roi(d, side)} | {roi(o, side)} |")
# derbies by date halves
d = sorted([r for r in rows if r[1]], key=lambda r: r[0].split("-")[1])
h = len({r[0] for r in d}) // 2
first = {r[0] for r in d[:h * 3]}
lines += ["", "Derbies, first vs second half of the period:", "", "| Pick | First half | Second half |", "|---|---|---|"]
for kind in ("favorite", "underdog", "draw"):
    for side in ("YES", "NO"):
        a = [r for r in d if r[0] in first and r[2] == kind]
        b = [r for r in d if r[0] not in first and r[2] == kind]
        lines.append(f"| {'Back' if side == 'YES' else 'Pick against'} the {kind} | {roi(a, side)} | {roi(b, side)} |")
lines += ["", "Derbies found:", ""] + sorted({f"- {r[0]}" for r in rows if r[1]})
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "forecast_test.md")
open(out, "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
