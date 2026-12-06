"""Stage 1: every settled, non-parlay Kalshi market with volume, from live and archived listings."""
import json, sys, time, threading, requests
from concurrent.futures import ThreadPoolExecutor
B = "https://api.elections.kalshi.com/trade-api/v2"
S = threading.local()
def sess():
    if not hasattr(S, "s"): S.s = requests.Session()
    return S.s
def get(path, params):
    for a in range(7):
        try:
            r = sess().get(B + path, params=params, timeout=40)
        except requests.RequestException:
            time.sleep(2 ** a); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(1.5 * 2 ** a); continue
        if r.status_code >= 400:
            return {}
        return r.json()
    return {}
MIN_CLOSE = time.mktime((2024, 11, 20, 0, 0, 0, 0, 0, 0))
KEEP = ("ticker", "event_ticker", "close_time", "open_time", "expected_expiration_time", "result",
        "volume_fp", "volume", "strike_type", "floor_strike", "cap_strike", "yes_sub_title", "title")
def num(m):
    for k in ("volume_fp", "volume"):
        try: return float(m.get(k) or 0)
        except ValueError: pass
    return 0
series = get("/series", {}).get("series", [])
print(len(series), "series", flush=True)
out = open("/home/claude/mkt/markets.jsonl", "w"); lock = threading.Lock(); cnt = {"m": 0, "s": 0}
def one(se):
    tk = se.get("ticker", "")
    if tk.startswith("KXMVE"): return
    meta = {"series": tk, "category": se.get("category"), "fee_type": se.get("fee_type"), "fee_mult": se.get("fee_multiplier")}
    rows = []
    for path in ("/markets", "/historical/markets"):
        p = {"series_ticker": tk, "limit": 1000}
        if path == "/markets": p["status"] = "settled"
        for _ in range(200):
            d = get(path, p)
            for m in d.get("markets", []) or []:
                if m.get("result") not in ("yes", "no") or num(m) < 200: continue
                try:
                    ct = time.mktime(time.strptime(m["close_time"][:19], "%Y-%m-%dT%H:%M:%S"))
                except Exception: continue
                if ct < MIN_CLOSE: continue
                r = {k: m.get(k) for k in KEEP}; r.update(meta); r["vol"] = num(m); r["arch"] = path != "/markets"
                rows.append(r)
            if not d.get("cursor"): break
            p["cursor"] = d["cursor"]
    with lock:
        for r in rows: out.write(json.dumps(r) + "\n")
        cnt["m"] += len(rows); cnt["s"] += 1
        if cnt["s"] % 200 == 0: print(cnt, flush=True); out.flush()
with ThreadPoolExecutor(8) as ex: list(ex.map(one, series))
out.close(); print("done", cnt, flush=True)
