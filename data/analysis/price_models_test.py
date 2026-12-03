"""Do the crypto and stock-index price models (models.py: lognormal from the coin/index price and
its volatility index) say which cheap-NO and lowprob picks are best? For every crypto (BTC, ETH)
and stock-index (S&P, Nasdaq, Dow, Russell) market in the backtests, rebuild the model's YES chance
at the moment of the pick from history (Deribit perpetual + DVOL hourly; Yahoo hourly index + VIX),
then compare profit by how far the market's YES price is above the model.
Writes data/sell_test.md (tables + raw model chances). Run on GitHub."""
import csv, os, re, sys, time, math, bisect, collections, datetime as dt
import requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import models

D = "data/"
LYF = [f for f in os.listdir(D) if f.startswith("backtest_picks_trades") and f.endswith(".csv")]
PYF = [f for f in os.listdir(D) if f.startswith("backtest_picks_oos365") and f.endswith(".csv")]
S = requests.Session()


def get(url, params, headers=None):
    for i in range(5):
        try:
            r = S.get(url, params=params, headers=headers or {}, timeout=40)
            if r.status_code == 429: time.sleep(10 * (i + 1)); continue
            r.raise_for_status(); return r.json()
        except Exception as e:
            print("get", url, str(e)[:120]); time.sleep(5 * (i + 1))
    return None


def load(files):
    d = {}
    for f in files:
        for x in csv.DictReader(open(D + f)):
            if x.get("type") not in ("crypto", "financial") or x.get("f0_through", "") == "": continue
            if x.get("spread") in ("", None) or float(x["spread"]) > 3: continue
            if not (models.crypto_currency(x["series"]) or models.stock_symbols(x["series"])): continue
            d.setdefault(x["ticker"], x)
    return sorted(d.values(), key=lambda x: x["entry"])


ly, py = load(LYF), load(PYF)
allr = ly + py
print(len(ly), len(py), "rows", flush=True)
ev = collections.defaultdict(set)
for f in LYF + PYF:
    for x in csv.DictReader(open(D + f)):
        m = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"])
        if m: ev[x["event"]].add(float(m.group(1)))


SW = {}                                     # series -> bracket width: smallest step seen in any event
for e, cs in ev.items():
    cs = sorted(cs)
    for a2, b2 in zip(cs, cs[1:]):
        ser = e.split("-")[0]
        if b2 - a2 > 0: SW[ser] = min(SW.get(ser, 1e18), b2 - a2)


def market(x):
    """floor/cap/strike_type rebuilt from the ticker and its event's other brackets."""
    b = re.search(r"-B(-?\d+(?:\.\d+)?)$", x["ticker"]); t = re.search(r"-T(-?\d+(?:\.\d+)?)$", x["ticker"])
    cs = sorted(ev.get(x["event"], ()))
    if b:
        c = float(b.group(1))
        w = SW.get(x["series"])
        if not w: return None
        return {"floor_strike": c - w / 2, "cap_strike": c + w / 2, "strike_type": "between"}
    if t:
        v = float(t.group(1))
        if cs and v < cs[0]: return {"cap_strike": v, "strike_type": "less"}
        return {"floor_strike": v, "strike_type": "greater"}
    return None


def ts(s): return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
lo_ts = min(ts(x["entry"]) for x in allr) - 86400; hi_ts = max(ts(x["entry"]) for x in allr) + 86400
H = {}   # name -> (sorted ts list, values)


def deribit_series(cur):
    sp, vo = [], []
    t = lo_ts
    while t < hi_ts:
        e = min(hi_ts, t + 40 * 86400)
        a = get(f"{models.DERIBIT}/get_tradingview_chart_data", {"instrument_name": f"{cur}-PERPETUAL",
                "start_timestamp": int(t * 1000), "end_timestamp": int(e * 1000), "resolution": "60"})
        if a and a.get("result", {}).get("status") == "ok":
            sp += list(zip([q / 1000 for q in a["result"]["ticks"]], a["result"]["close"]))
        v = get(f"{models.DERIBIT}/get_volatility_index_data", {"currency": cur, "start_timestamp": int(t * 1000),
                "end_timestamp": int(e * 1000), "resolution": "3600"})
        if v: vo += [(r[0] / 1000, float(r[4])) for r in v.get("result", {}).get("data", [])]
        t = e; time.sleep(0.5)
    return sorted(sp), sorted(vo)


def yahoo(sym):
    d = get(models.YAHOO + requests.utils.quote(sym), {"interval": "1h", "range": "730d"}, models.BROWSER)
    if not d: return []
    r = d["chart"]["result"][0]
    return sorted((t, c) for t, c in zip(r.get("timestamp", []), r["indicators"]["quote"][0]["close"]) if c is not None)


for cur in ("BTC", "ETH"):
    sp, vo = deribit_series(cur)
    H[cur] = (sp, vo); print(cur, len(sp), len(vo), flush=True)
for pre, (a, b) in models.STOCK_INDEX.items():
    H[pre] = (yahoo(a), yahoo(b)); print(pre, len(H[pre][0]), len(H[pre][1]), flush=True)


def at(series, t, maxage):
    if not series: return None
    xs = [p[0] for p in series]; i = bisect.bisect_right(xs, t) - 1
    if i < 0 or t - xs[i] > maxage: return None
    return series[i][1]


def model_yes(x):
    m = market(x)
    if not m: return None
    t = ts(x["entry"]); hl = float(x["hours_left"] or 0)
    if hl <= 0: return None
    cur = models.crypto_currency(x["series"])
    if cur:
        spot, vol = at(H[cur][0], t, 7200), at(H[cur][1], t, 7200)
        if spot is None or vol is None: return None
        p = models.lognormal_prob(m, spot, vol / 100 if vol > 5 else vol, hl, models.FAT_TAIL)
    else:
        syms = models.stock_symbols(x["series"]); pre = next(k for k, v in models.STOCK_INDEX.items() if v == syms)
        spot, vol = at(H[pre][0], t, 4 * 86400), at(H[pre][1], t, 4 * 86400)
        if spot is None or vol is None: return None
        p = models.lognormal_prob(m, spot, vol / 100, hl, models.STOCK_FAT_TAIL)
    return None if p is None else p * 100


M = {}
for x in allr:
    p = model_yes(x)
    if p is not None: M[x["ticker"]] = p
mid = ly[len(ly) // 2]["entry"][:10] if ly else "9"
W = {"first half": [x for x in ly if x["entry"][:10] < mid], "second half": [x for x in ly if x["entry"][:10] >= mid], "year before": py}


def st(rs):
    if len(rs) < 30: return f"few ({len(rs)})"
    c = p = w = 0
    for x in rs:
        k = float(x["no_price"]) + float(x["fee"]); c += k; p += (100 if x["result"] == "no" else 0) - k; w += x["result"] == "no"
    return f"win {w / len(rs):.0%}, {p / c:+.0%} ({len(rs)})"


out = ["# Crypto and stock-index price models vs results", "",
       "Rows with a model chance: " + str({k: sum(x["ticker"] in M for x in v) for k, v in W.items()}) +
       " of " + str({k: len(v) for k, v in W.items()}), ""]
for band, lo, hi in (("lowprobs YES 2-30", 2, 30), ("cheap NO band YES 50-90", 50, 90.01)):
    out += [f"## {band}: NO profit by market YES minus model YES", "", "| gap | " + " | ".join(W) + " |", "|---|" + "---|" * len(W)]
    for lab, f in (("model above market (gap < 0)", lambda g: g < 0), ("0-10 pts", lambda g: 0 <= g < 10),
                   ("10-30 pts", lambda g: 10 <= g < 30), ("30+ pts", lambda g: g >= 30)):
        out.append(f"| {lab} | " + " | ".join(st([x for x in v if x["ticker"] in M and lo <= float(x["yes_mid"]) < hi
                                                     and f(float(x["yes_mid"]) - M[x["ticker"]])]) for v in W.values()) + " |")
    out.append("")
out += ["## Raw model chances (ticker,model_yes_pct)", "```"] + [f"{t},{p:.1f}" for t, p in sorted(M.items())] + ["```"]
open(D + "sell_test.md", "w").write("\n".join(out) + "\n")
print("\n".join(out[:30]))
