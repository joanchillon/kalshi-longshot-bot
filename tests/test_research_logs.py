import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Research logs SK-1, SK-2, SK-3 and K-C3 (Dec 9 2026): LOG ONLY.
Proves the rows and columns, the dedup, that certain_no.csv and picks.csv keep their old header,
that a live run with the logs on, off or crashing sends the same orders and makes the same API
calls, and that the sync hands the new files over.
Run:  python tests/test_research_logs.py   (offline, no keys)"""
import csv, datetime as dt, hashlib, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402
import edges  # noqa: E402
import rules  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


NAMES = ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "CACHE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "SCANLOG_FILE",
         "SHADOW_LF_FILE", "PRED_FILE", "BOOK_FILE", "FEATURE_FILE", "ORDERS_FILE", "QUEUE_FILE", "ARMS_FILE",
         "CERTAIN_FILE", "METAR_FILE", "PICK_FILE", "FILL_FILE", "CLV_FILE", "ALL_FILL_FILE",
         "CERTAIN_V2_FILE", "PICKS_V2_FILE", "BOOK_FLAGS_FILE")


def fresh():
    d = tempfile.mkdtemp()
    for name in NAMES:
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d


def rows(path):
    return list(csv.DictReader(open(path))) if os.path.exists(path) else []


def header(path):
    return open(path).readline().strip().split(",") if os.path.exists(path) else []


now = kb.now()
today = now.astimezone(kb.ZoneInfo("America/New_York")).strftime("%y%b%d").upper()


def mk(ticker, yb, ya, h=5, **kw):
    m = {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "yes_bid": yb, "yes_ask": ya,
         "volume_24h": 900, "close_time": (now + dt.timedelta(hours=h)).isoformat(), "title": ticker}
    m.update(kw)
    return m


# ---- 1. SK-1 / SK-2: certain_no_v2.csv
fresh()
real_check, real_high, real_cached = edges.same_day_reading_check, edges.high_so_far, edges.metar_cached
edges.same_day_reading_check = lambda m, *a: "certain_no" if m["ticker"].endswith("-T65") else None
edges.high_so_far = lambda *a, **k: 71.0
edges.metar_cached = lambda series, state: {"high": 71.0, "low": 48.2, "obs": []}
t = f"KXHIGHNY-{today}-T65"
st = {}
kb.watch_certain_no(mk(t, 0, 2, strike_type="less", floor_strike=65, yes_bid_size_fp="0.00"), st)
kb.watch_certain_no(mk(t, 0, 2, strike_type="less", floor_strike=65), st)
check("certain_no.csv keeps its old header and one row", header(kb.CERTAIN_FILE) == kb.CERTAIN_FIELDS
      and len(rows(kb.CERTAIN_FILE)) == 1)
v2 = rows(kb.CERTAIN_V2_FILE)
check("certain_no_v2.csv: header = old columns + yes_bid_size, tipo, low_so_far_f, lluvia_in, mercado_tipo",
      header(kb.CERTAIN_V2_FILE) == kb.CERTAIN_FIELDS + ["yes_bid_size", "tipo", "low_so_far_f", "lluvia_in", "mercado_tipo"])
check("v2 certain row has the same values plus the new ones",
      len(v2) == 1 and v2[0]["tipo"] == "primera" and v2[0]["mercado_tipo"] == "max" and v2[0]["low_so_far_f"] == "48.2"
      and v2[0]["high_so_far_f"] == "71.0" and {k: v2[0][k] for k in kb.CERTAIN_FIELDS if k != "time"}
      == {k: rows(kb.CERTAIN_FILE)[0][k] for k in kb.CERTAIN_FIELDS if k != "time"}, v2)
kb.watch_certain_no(mk(t, 3, 5, strike_type="less", floor_strike=65, yes_bid_size_fp="42.00"), st)
kb.watch_certain_no(mk(t, 4, 6, strike_type="less", floor_strike=65), st)
kb.watch_certain_no(mk(t, 0, 6, strike_type="less", floor_strike=65), st)
kb.watch_certain_no(mk(t, 5, 6, strike_type="less", floor_strike=65), st)
v2 = rows(kb.CERTAIN_V2_FILE)
app = [r for r in v2 if r["tipo"] == "cambio_bid"]
check("yes bid 0 -> 3: one yes_bid_appeared row with its size, once a day",
      len(app) == 1 and app[0]["yes_bid_c"] == "3" and float(app[0]["yes_bid_size"]) == 42, app)
check("certain_no.csv still has one row (no extra rows there)", len(rows(kb.CERTAIN_FILE)) == 1)
t2 = f"KXHIGHNY-{today}-B70.5"
kb.watch_certain_no(mk(t2.replace("B70.5", "T65"), 4, 6), {})   # starts with a bid: never "appeared"
# control rows
ctl = {"certain_seen": dict(st["certain_seen"])}
for m in (mk(f"KXHIGHNY-{today}-B70.5", 5, 7),          # NO 95: control
          mk(f"KXHIGHNY-{today}-B72.5", 5, 7),          # same: control
          mk(f"KXLOWTNY-{today}-T40", 10, 12),          # NO 90: control (both ends included)
          mk(f"KXLOWTNY-{today}-T41", 2, 4),            # NO 98: outside the band
          mk(f"KXHIGHNY-{today}-B60.5", 20, 22),        # NO 80: outside the band
          mk(t, 5, 7),                                  # decided (certain today): not a control
          mk("KXHIGHNY-27JAN05-B70.5", 5, 7)):          # not today
    kb.watch_weather_control(m, ctl)
kb.watch_weather_control(mk(f"KXHIGHNY-{today}-B70.5", 5, 7), ctl)   # second time today: deduped
c = [r for r in rows(kb.CERTAIN_V2_FILE) if r["tipo"] == "control"]
check("control rows: same-day, undecided, NO 90 to 97c, once a day",
      sorted(r["ticker"] for r in c) == sorted([f"KXHIGHNY-{today}-B70.5", f"KXHIGHNY-{today}-B72.5",
                                                 f"KXLOWTNY-{today}-T40"]), [r["ticker"] for r in c])
check("control rows carry low and high so far", all(r["low_so_far_f"] == "48.2" and r["high_so_far_f"] == "71.0"
                                                     for r in c))
check("mercado_tipo: max for highs, min for lows",
      {r["ticker"][:8]: r["mercado_tipo"] for r in c} == {"KXHIGHNY": "max", "KXLOWTNY": "min"}
      and kb.mercado_tipo({"ticker": "KXHIGHNY-X-T90", "strike_type": "greater"}) == "mas_de_x"
      and kb.mercado_tipo({"ticker": "KXRAINNYC-X"}) == "lluvia" and all(r["lluvia_in"] == "" for r in c))
kb.CERTAIN_V2_ON = False
kb.watch_weather_control(mk(f"KXHIGHNY-{today}-B74.5", 5, 7), {})
kb.CERTAIN_V2_ON = True
check("switch off: no control row", len([r for r in rows(kb.CERTAIN_V2_FILE) if r["tipo"] == "control"]) == 3)
# a crash inside the v2 log never stops the old certain row
fresh()
real_row = kb.certain_v2_row
kb.certain_v2_row = lambda *a, **k: 1 / 0
kb.watch_certain_no(mk(t, 0, 2, strike_type="less", floor_strike=65), {})
kb.certain_v2_row = real_row
check("v2 log crash: certain_no.csv row still written, one warn row",
      len(rows(kb.CERTAIN_FILE)) == 1 and "research log certain_v2" in open(kb.LOG_FILE).read())
edges.same_day_reading_check, edges.high_so_far, edges.metar_cached = real_check, real_high, real_cached

# ---- 1b. high_so_far keeps today's low and the newest reading times in its cache (same single fetch)
calls = []
base = int(now.timestamp()) - 1800
obs = [{"obsTime": base - 3600 * i, "temp": 10 - i} for i in range(12)]
st2 = {}
h = edges.high_so_far("KXHIGHNY", st2, get=lambda url, p: calls.append(p) or obs)
hit = st2["metar"]["KNYC"]
check("high_so_far: one fetch, high unchanged, low and newest 8 reading times cached",
      len(calls) == 1 and h == max(hit["high"], h) and hit["obs"] == sorted(o["obsTime"] for o in obs)[-8:]
      and hit["low"] is not None and hit["low"] <= hit["high"], hit)
check("metar_cached reads the cache and never fetches", edges.metar_cached("KXLOWTNY", st2) is hit
      and edges.metar_cached("KXHIGHZZZ", st2) is None and len(calls) == 1)

# ---- 2. SK-3: picks_v2.csv
fresh()
fill = (now - dt.timedelta(minutes=20)).replace(microsecond=0)
edges.weather_check.state = {"metar": {"KNYC": {"obs": [int(fill.timestamp()) - 1500, int(fill.timestamp()) + 60]}}}
st3 = {"metar_last": {"KNYC": int(fill.timestamp()) - 600}}
kb.log_pick_v2(st3, {"fill_time": fill.isoformat(), "ticker": f"KXLOWTNY-{today}-T40", "contracts": 3,
                     "no_price_c": 95, "cost_usd": 2.85})
kb.log_pick_v2(st3, {"fill_time": fill.isoformat(), "ticker": "KXFED-26DEC-T4", "contracts": 1,
                     "no_price_c": 90, "cost_usd": 0.9})
p = rows(kb.PICKS_V2_FILE)
check("picks_v2.csv header = picks.csv columns + metar_station, metar_obs_time, metar_age_min",
      header(kb.PICKS_V2_FILE) == kb.PICK_FIELDS + ["metar_station", "metar_obs_time", "metar_age_min"])
check("metar_age_min: newest reading at or before the fill (log_metar's 10 min beats the cache's 25)",
      p[0]["metar_station"] == "KNYC" and p[0]["metar_age_min"] == "10.0", p[:1])
check("not weather: METAR columns empty", p[1]["metar_station"] == "" and p[1]["metar_age_min"] == "", p[1:])
edges.weather_check.state = {}

# ---- 3. K-C3: book_flags.csv
fresh()
book_hot = {"orderbook_fp": {"yes_dollars": [["0.03", "500.00"], ["0.02", "100.00"]],
                             "no_dollars": [["0.95", "50.00"], ["0.80", "999.00"]]}}
book_calm = {"orderbook_fp": {"yes_dollars": [["0.03", "10.00"]], "no_dollars": [["0.95", "50.00"]]}}
st4 = {}
tk = f"KXHIGHNY-{today}-T30"
kb.log_book_flag.pending = []
kb.log_book_flag(st4, tk, 95, book_hot)
kb.log_book_flag(st4, tk, 95, book_hot)                # same window, same flag: deduped
kb.log_book_flag(st4, tk, 95, book_calm)               # flag changed: logged
kb.log_book_flag(st4, "KXFED-26DEC-T4", 90, book_hot)  # not weather: never logged
kb.log_book_flag(st4, tk + "X", 95, None)              # no book read: no row
check("rows wait in memory until the orders are sent", not os.path.exists(kb.BOOK_FLAGS_FILE))
st4["orders_open"] = {"oid-9": {"ticker": tk, "placed": kb.now().isoformat(timespec="seconds")},
                      "oid-old": {"ticker": tk + "Y", "placed": "2026-01-01T00:00:00+00:00"}}
kb.log_book_flag(st4, tk + "Y", 95, book_hot)          # an old order on it: still "skip"
kb.flush_book_flags(st4)
b = rows(kb.BOOK_FLAGS_FILE)
check("book_flags.csv header", header(kb.BOOK_FLAGS_FILE) ==
      ["time", "ticker", "no_price_c", "arm", "marcado", "yes_cerca", "no_cerca", "order_id"])
check("one row per ticker, flag and 30 min; weather only; book read only",
      [(r["ticker"], r["marcado"]) for r in b] == [(tk, "1"), (tk, "0"), (tk + "Y", "1")], b)
check("contracts near the price read from orderbook_fp", b[0]["yes_cerca"] == "600.0" and b[0]["no_cerca"] == "50.0", b[0])
check("order_id: the order placed in that scan, else skip",
      [r["order_id"] for r in b] == ["oid-9", "oid-9", "skip"], [r["order_id"] for r in b])
check("the live filter still never fires on orderbook_fp (unchanged)", edges.yes_pressure(book_hot) is False)
want = "salta" if int(hashlib.sha256(("K-C3|" + tk).encode()).hexdigest()[:8], 16) % 100 < 50 else "coloca"
check("arm by the salted hash (label only)", b[0]["arm"] == want)
arms = [kb.k_c3_arm(f"KXHIGHNY-{today}-T{i}") for i in range(200)]
check("arms split roughly in half", 70 < arms.count("salta") < 130 and set(arms) == {"salta", "coloca"},
      arms.count("salta"))
st4["book_flags"][f"{tk}|0"] -= kb.BOOK_FLAGS_EVERY_S + 1
kb.log_book_flag(st4, tk, 95, book_calm)
kb.flush_book_flags(st4)
check("after 30 min a new row", len(rows(kb.BOOK_FLAGS_FILE)) == 4)
check("dedup state stays on the server (cache keys, never synced)",
      "book_flags" in kb.CACHE_KEYS and "certain_ctrl_seen" in kb.CACHE_KEYS)

# ---- 4. a live run: logs on, off or crashing -> the same orders and the same API calls
kb.DRY_RUN = False
real_edges_check, real_news, real_open = kb.edges.check, kb.edges.in_news_window, kb.opening_mid
kb.edges.check = lambda m, *a, **k: (True, "ok")
kb.edges.in_news_window = lambda *a, **k: None
kb.opening_mid = lambda *a, **k: None
day = (now + dt.timedelta(hours=20)).strftime("%y%b%d").upper()
MARKETS = [mk(f"KXHIGHNY-{day}-T30", 2, 4, 20), mk(f"KXHIGHNY-{today}-B70.5", 5, 7, 6),
           mk(f"KXLOWTNY-{today}-T40", 4, 6, 6)]
FILL = {"trade_id": "tr1", "fill_id": "f1", "order_id": "o0", "ticker": f"KXLOWTNY-{today}-T40", "side": "no",
        "action": "buy", "count": 2, "no_price": 95, "yes_price": 5,
        "created_time": (now - dt.timedelta(minutes=5)).isoformat().replace("+00:00", "Z")}


class FakeKapp:
    def __init__(self):
        self.calls, self.posts = [], []

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method in ("POST", "PUT"):
            b_ = {k: v for k, v in body.items() if k not in ("client_order_id", "expiration_time")}
            self.posts.append(b_)
            return {"order_id": f"o{len(self.posts)}"}
        if path == "/portfolio/balance":
            return {"balance": 10000, "portfolio_value": 0}
        if path.endswith("/orderbook"):
            return book_hot
        raise RuntimeError("offline")

    def paged(self, path, key, params, *a):
        self.calls.append(("GET", path))
        if path == "/markets":
            return iter([dict(m) for m in MARKETS])
        if path == "/portfolio/fills":
            return iter([dict(FILL)])
        return iter([])


def live_run(on, crash=False):
    fresh()
    kb.CERTAIN_V2_ON = kb.PICKS_V2_ON = kb.BOOK_FLAGS_ON = on
    kb.save_state({"peak_equity_c": 10000})
    saved = (kb.log_book_flag, kb.watch_weather_control, kb.log_pick_v2, kb.certain_v2_row)
    if crash:
        def boom(*a, **k):
            raise ValueError("research log bug")
        kb.log_book_flag = kb.watch_weather_control = kb.log_pick_v2 = kb.certain_v2_row = boom
    k = FakeKapp()
    kb.run_once(k)
    kb.log_book_flag, kb.watch_weather_control, kb.log_pick_v2, kb.certain_v2_row = saved
    kb.CERTAIN_V2_ON = kb.PICKS_V2_ON = kb.BOOK_FLAGS_ON = True
    return k, {n: rows(getattr(kb, n)) for n in ("BOOK_FLAGS_FILE", "PICKS_V2_FILE", "CERTAIN_V2_FILE",
                                                  "PICK_FILE")}


on, on_rows = live_run(True)
off, off_rows = live_run(False)
bad, bad_rows = live_run(True, crash=True)
check("live run: the three weather tails are still ordered", sorted(p_["ticker"] for p_ in on.posts) == sorted(m_["ticker"] for m_ in MARKETS),
      on.posts)
check("logs on vs off: identical orders", on.posts == off.posts, (on.posts, off.posts))
check("logs on vs off: identical API calls, no extra requests", on.calls == off.calls)
check("logs crashing: identical orders and API calls", bad.posts == off.posts and bad.calls == off.calls)
check("logs on: book flag and picks_v2 rows written", len(on_rows["BOOK_FLAGS_FILE"]) == 3
      and sorted(r["order_id"] for r in on_rows["BOOK_FLAGS_FILE"]) == ["o1", "o2", "o3"]
      and len(on_rows["PICKS_V2_FILE"]) == 1 and on_rows["PICK_FILE"] == off_rows["PICK_FILE"], on_rows)
check("logs off: no new files", not off_rows["BOOK_FLAGS_FILE"] and not off_rows["PICKS_V2_FILE"]
      and not off_rows["CERTAIN_V2_FILE"])
check("picks.csv identical with the logs on, off or crashing",
      on_rows["PICK_FILE"] == off_rows["PICK_FILE"] == bad_rows["PICK_FILE"] and len(off_rows["PICK_FILE"]) == 1)
check("live settings unchanged", rules.WEATHER_TAILS_ONLY is True and kb.MAX_AT_RISK == 0.70)
kb.edges.check, kb.edges.in_news_window, kb.opening_mid = real_edges_check, real_news, real_open

# ---- 5. the sync carries the new files to the repo
import server  # noqa: E402
server.STATUS["state_restored"] = True
fresh()
for n in ("CERTAIN_V2_FILE", "PICKS_V2_FILE", "BOOK_FLAGS_FILE"):
    setattr(server.kb, n, getattr(kb, n))
kb.log_book_flag({}, tk, 95, book_hot)
kb.flush_book_flags({})
kb.append_rows(kb.CERTAIN_V2_FILE, kb.CERTAIN_V2_FIELDS, [{"ticker": tk, "tipo": "control"}])
kb.append_rows(kb.PICKS_V2_FILE, kb.PICKS_V2_FIELDS, [{"ticker": tk, "metar_age_min": 7}])
out = server.sync({})
check("sync hands the three files over and clears them",
      [r["ticker"] for r in out["book_flag_rows"]] == [tk] and [r["tipo"] for r in out["certain_v2_rows"]] == ["control"]
      and [r["metar_age_min"] for r in out["pick_v2_rows"]] == ["7"]
      and not any(os.path.exists(getattr(kb, n)) for n in ("CERTAIN_V2_FILE", "PICKS_V2_FILE", "BOOK_FLAGS_FILE")))
src = open(os.path.join(os.path.dirname(__file__), "..", "remote_run.py")).read()
check("remote_run appends the three files in data/",
      all(s_ in src for s_ in ('"certain_no_v2.csv", kb2.CERTAIN_V2_FIELDS, "certain_v2_rows"',
                               '"picks_v2.csv", kb2.PICKS_V2_FIELDS, "pick_v2_rows"',
                               '"book_flags.csv", kb2.BOOK_FLAGS_FIELDS, "book_flag_rows"')))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
