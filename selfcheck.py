"""
End to end self check against live Kapp data, without placing anything.

Runs the engine's real scan (find_candidates) with a read-only public client, then checks
every candidate against the rules it is supposed to obey, and lists how every
lowprob priced market got classified so a wrong category stands out.
Writes data/selfcheck.md. Run from GitHub: Actions > World analysis > script selfcheck.py
"""

import collections
import os
import sys

import requests

import edges
import engine as kb
import rules


import endpoints
if endpoints.env("K_BASE", "BASE"):
    kb.BASE = endpoints.env("K_BASE", "BASE")      # e.g. endpoints.EXTERNAL


class PublicKapp:
    """Read only: public market data needs no key."""

    def __init__(self):
        self.s = requests.Session()

    def req(self, method, path, params=None, body=None):
        assert method == "GET", "self check never writes"
        for attempt in range(7):
            r = self.s.get(kb.BASE + kb.API + path, params=params, timeout=20)
            if r.status_code == 429 or r.status_code >= 500:
                import time
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"GET {path} kept failing")

    def paged(self, path, key, params):
        params = dict(params)
        while True:
            data = self.req("GET", path, params=params)
            yield from data.get(key, [])
            if not data.get("cursor"):
                return
            params["cursor"] = data["cursor"]


def problems_for(c, st):
    """Every rule the live engine must obey for a candidate it would pick."""
    out = []
    series = c["series"]
    cat = (st.get("series_cat", {}).get(series) or {}).get("c", "")
    mtype = rules.classify(series, cat)
    rule = rules.TYPES.get(mtype)
    y = c.get("yes_mid")
    if c.get("reason") == "weather_impossible_value":
        return out                                   # allowed at any price by design
    if rules.sports_fav(mtype, y, series):
        if c.get("price") is None or not (28 <= c["price"] <= 52):
            out.append(f"odd NO price {c.get('price')} for a sports favorite")
        return out
    if rules.mid_no(mtype, y):
        if c.get("price") is None or not (8 <= c["price"] <= 52):
            out.append(f"odd NO price {c.get('price')} for the cheap NO band")
        return out
    if not rule:
        out.append(f"type {mtype} is switched off")
        return out
    lo, hi = rule["yes"]
    if y is None or not (lo <= y <= hi):
        out.append(f"YES {y} outside {lo}-{hi}")
    elif rule.get("skip_yes") and rule["skip_yes"][0] <= y < rule["skip_yes"][1]:
        out.append(f"YES {y} inside the skipped gap {rule['skip_yes']}")
    if series.startswith(rules.DROPPED):
        out.append("dropped series")
    if rules.is_touch(series, mtype):
        out.append("touch market")
    if mtype == "financial" and not edges.single_stock(series):
        out.append("financial but not a single stock")
    if c.get("price") is None or not (100 - hi - 3 <= c["price"] <= 99):   # NO = 100 - YES
        out.append(f"odd NO price {c.get('price')}")
    if c.get("net") is not None and c["net"] < kb.MIN_NET_RETURN:
        out.append(f"net {c['net']:.3f} under minimum")
    return out


def main():
    k = PublicKapp()
    st = {}
    kb.DRY_RUN = True
    cands = kb.find_candidates(k, st, set())
    lines = ["# Self check", "", f"Run {kb.now().isoformat(timespec='minutes')}", "",
             f"Scan filters: `{getattr(kb.find_candidates, 'last_stats', {})}`", ""]
    bad = 0
    lines += ["", f"## {len(cands)} candidates the engine would pick now", "",
              "| ticker | type | reason | YES | NO price | net | problems |", "|---|---|---|---|---|---|---|"]
    for c in cands:
        cat = (st.get("series_cat", {}).get(c["series"]) or {}).get("c", "")
        probs = problems_for(c, st)
        bad += bool(probs)
        lines.append(f"| {c['ticker']} | {rules.classify(c['series'], cat)} | {c.get('reason')} | "
                     f"{c.get('yes_mid')} | {c.get('price')} | {c.get('net', 0):.1%} | "
                     f"{'; '.join(probs) or 'ok'} |")
    lines += ["", f"**Candidates breaking a rule: {bad}**", ""]

    # how every lowprob priced market in the window is classified
    by_type = collections.defaultdict(collections.Counter)
    cats = st.get("series_cat", {})
    t0 = kb.now()
    params = {"status": "open", "limit": 1000, "mve_filter": "exclude",
              "min_close_ts": int((t0 + kb.dt.timedelta(hours=kb.MIN_HOURS_TO_CLOSE)).timestamp()),
              "max_close_ts": int((t0 + kb.dt.timedelta(days=kb.MAX_DAYS_TO_CLOSE)).timestamp())}
    for m in k.paged("/markets", "markets", params):
        yb, ya = kb.cents(m, "yes_bid"), kb.cents(m, "yes_ask")
        if not yb or not ya or not (kb.YES_MIN <= (yb + ya) / 2 <= kb.YES_MAX):
            continue
        s = kb.series_of(m["ticker"])
        cat = (cats.get(s) or {}).get("c", "")
        by_type[rules.classify(s, cat)][f"{s} ({cat or 'no category cached'})"] += 1
    lines += ["## How lowprob priced markets are classified", ""]
    for t, cnt in sorted(by_type.items(), key=lambda kv: -sum(kv[1].values())):
        on = "ON" if rules.TYPES.get(t) else "off"
        lines.append(f"**{t}** ({on}): {sum(cnt.values())} markets. Top series: "
                     + ", ".join(f"{s} x{n}" for s, n in cnt.most_common(12)))
        lines.append("")
    os.makedirs("data", exist_ok=True)
    with open(os.path.join("data", "selfcheck.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[:80]))
    return 0                      # results are in the file; don't fail the save step


if __name__ == "__main__":
    sys.exit(main())
