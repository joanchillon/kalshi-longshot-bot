import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Shadow test of late near-certain favorites (Joan, Dec 6 2026): LOG ONLY.
Proves it logs the right markets once, stops after two weeks, makes no API calls, never sends an
order, and leaves the live run (API calls, candidates, orders) exactly as it is with the shadow off.
Run:  python tests/test_shadow_late_favorites.py   (offline, no keys)"""
import csv, datetime as dt, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402
import rules  # noqa: E402
from lease_for_tests import grant; grant(kb)  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


now = kb.now()


def iso(h):
    return (now + dt.timedelta(hours=h)).isoformat().replace("+00:00", "Z")


def mk(ticker, yb, ya, h, vol=1000, **kw):
    m = {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "yes_bid": yb, "yes_ask": ya,
         "volume_24h": vol, "close_time": iso(h), "title": ticker}
    m.update(kw)
    return m


def fresh():
    d = tempfile.mkdtemp()
    for name in ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "SCANLOG_FILE",
                 "SHADOW_LF_FILE", "PRED_FILE", "BOOK_FILE", "FEATURE_FILE", "ORDERS_FILE", "QUEUE_FILE",
                 "CERTAIN_FILE", "METAR_FILE", "PICK_FILE", "FILL_FILE", "CLV_FILE"):
        setattr(kb, name, os.path.join(d, name.lower()))
    kb.DATA_DIR = d


def rows():
    return list(csv.DictReader(open(kb.SHADOW_LF_FILE))) if os.path.exists(kb.SHADOW_LF_FILE) else []


CATS = {"KXFED": {"c": "Economics"}, "KXNBAGAME": {"c": "Sports"}}

# ---- 1. which markets are logged (unit level, no client at all: the function takes none)
fresh()
st = {"series_cat": dict(CATS)}
cases = [
    ("qualifies: YES 95c, 3h left, economics", mk("KXFED-26DEC-T4", 94, 96, 3, yes_ask_size_fp="1250.00",
                                                   yes_bid_size_fp="80.00", volume_fp="40000.00",
                                                   open_interest_fp="9000.00"), True),
    ("YES 93c: too low", mk("KXFED-26DEC-T5", 92, 94, 3), False),
    ("YES 98c: too high", mk("KXFED-26DEC-T6", 97, 99, 3), False),
    ("spread 3c: too wide", mk("KXFED-26DEC-T7", 94, 97, 3), False),
    ("7h left: too early", mk("KXFED-26DEC-T8", 94, 96, 7), False),
    ("30 min left: too late", mk("KXFED-26DEC-T9", 94, 96, 0.5), False),
    ("expected end in 2h counts even if close is later",
     mk("KXNEWSER-26DEC-T10", 95, 96, 48, expected_expiration_time=iso(2)), True),
    ("sports category excluded", mk("KXNBAGAME-26DEC06LALBOS-LAL", 95, 96, 2), False),
    ("uncategorized game series excluded", mk("KXCS2GAME-26DEC061300ABCDEF-ABC", 95, 96, 2), False),
    ("low volume excluded", mk("KXFED-26DEC-T11", 94, 96, 3, vol=50), False),
    ("no quote excluded", mk("KXFED-26DEC-T12", 0, 96, 3), False),
]
for name, m, want in cases:
    got = kb.shadow_late_favorite(m, st, now)
    check(name, got == want, f"got {got}")
r = rows()
check("logged rows carry price and category", r and r[0]["ticker"] == "KXFED-26DEC-T4" and r[0]["would_pay_c"] == "96"
      and r[0]["category"] == "Economics" and r[0]["yes_mid"] == "95.0", r[:1])
check("unknown category logged as unknown", any(x["category"] == "unknown" for x in r))
check("liquidity logged: contracts at the ask, bid size, ask in dollars, volume, open interest",
      r and float(r[0]["yes_ask_size"]) == 1250 and float(r[0]["yes_bid_size"]) == 80
      and float(r[0]["ask_depth_usd"]) == 1200.0 and float(r[0]["volume_total"]) == 40000
      and float(r[0]["open_interest"]) == 9000, r[:1])
check("liquidity missing from the market row: logged as 0, no error",
      [x for x in r if x["ticker"] == "KXNEWSER-26DEC-T10"][0]["yes_ask_size"] in ("0.0", "0"))
check("same market logged only once", kb.shadow_late_favorite(mk("KXFED-26DEC-T4", 94, 96, 2), st, now) is False
      and len(rows()) == 2)
# ---- 1b. the 14 day clock
check("a market outside the range logs nothing",
      kb.shadow_late_favorite(mk("KXFED-26DEC-T50", 50, 52, 3), {"series_cat": {}}, now) is False)
st0 = {"series_cat": {}}
kb.shadow_late_favorite(mk("KXFED-26DEC-T51", 50, 52, 3), st0, now)
check("clock start saved even when nothing qualified", st0.get("shadow_lf_started") == now.timestamp())
day13 = now + dt.timedelta(days=13, hours=23)
check("still logging on day 14",
      kb.shadow_late_favorite(mk("KXFED-26DEC-T52", 94, 96, 3, close_time=(day13 + dt.timedelta(hours=3)).isoformat()),
                              st0, day13) is True)
day15 = now + dt.timedelta(days=14, minutes=1)
n_before = (open(kb.LOG_FILE).read().count("shadow test of late favorites ended")
                        if os.path.exists(kb.LOG_FILE) else 0)
for i in range(3):
    kb.shadow_late_favorite(mk(f"KXFED-26DEC-T6{i}", 94, 96, 3, close_time=(day15 + dt.timedelta(hours=3)).isoformat()),
                            st0, day15)
ended = open(kb.LOG_FILE).read().count("shadow test of late favorites ended") if os.path.exists(kb.LOG_FILE) else 0
check("nothing logged after 14 days, end noted once", ended == n_before + 1 and "shadow_lf_ended" in st0)
import server as _srv  # noqa: E402
restarted = {"series_cat": {}}
kb.shadow_late_favorite(mk("KXFED-26DEC-T70", 50, 52, 3), restarted, day13)     # live state after a restart
merged = _srv.merge_state({"shadow_lf_started": now.timestamp()}, restarted)
check("restart: the merge keeps the original start (clock never restarts)",
      merged["shadow_lf_started"] == now.timestamp())
merged = _srv.merge_state({}, {"shadow_lf_started": now.timestamp()})
check("restart with no saved start: live start kept", merged["shadow_lf_started"] == now.timestamp())
d_state = tempfile.mkdtemp()
_sf = kb.STATE_FILE
kb.STATE_FILE = os.path.join(d_state, "state.json")
kb.save_state({"shadow_lf_started": now.timestamp(), "shadow_lf_seen": {"X": 1}})
check("clock and seen list survive a save and load (state.json is synced to the repo)",
      kb.load_state().get("shadow_lf_started") == now.timestamp() and kb.load_state().get("shadow_lf_seen") == {"X": 1})
kb.STATE_FILE = _sf
later = now + dt.timedelta(days=kb.SHADOW_LF_DAYS, hours=1)
check("stops by itself after two weeks",
      kb.shadow_late_favorite(mk("KXFED-27JAN-T4", 94, 96, 3, close_time=(later + dt.timedelta(hours=3)).isoformat()),
                              st, later) is False)
kb.SHADOW_LF_ON = False
check("switch off: nothing logged", kb.shadow_late_favorite(mk("KXFED-26DEC-T20", 94, 96, 3), {"series_cat": {}}, now) is False)
kb.SHADOW_LF_ON = True

# ---- 2. a live run with the shadow on is identical to one with it off, apart from the shadow file
kb.DRY_RUN = False
kb.edges.check = lambda m, *a, **k: (True, "ok")
kb.edges.in_news_window = lambda *a, **k: None
kb.opening_mid = lambda *a, **k: None
day = (now + dt.timedelta(hours=20)).strftime("%y%b%d").upper()
MARKETS = [
    mk(f"KXHIGHNY-{day}-T30", 2, 4, 20),                      # weather tail: the live strategy
    mk("KXFED-26DEC-T4", 94, 96, 3),                           # late favorite: shadow only
    mk("KXFED-26DEC-T13", 95, 97, 1.5),                        # late favorite: shadow only
    mk("KXNBAGAME-26DEC06LALBOS-LAL", 95, 96, 2),             # sports: neither
]


class FakeKapp:
    def __init__(self):
        self.calls, self.posts = [], []

    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if method in ("POST", "PUT"):
            b = {k: v for k, v in body.items() if k not in ("client_order_id", "expiration_time")}
            self.posts.append(b)
            return {"order_id": f"o{len(self.posts)}"}
        if path == "/portfolio/balance":
            return {"balance": 10000, "portfolio_value": 0}
        raise RuntimeError("offline")

    def paged(self, path, key, params):
        self.calls.append(("GET", path))
        if path == "/markets":
            return iter([dict(m) for m in MARKETS])
        return iter([])


def live_run(shadow_on, raise_inside=False):
    fresh()
    kb.SHADOW_LF_ON = shadow_on
    kb.save_state({"peak_equity_c": 10000, "series_cat": dict(CATS)})
    real = kb.shadow_late_favorite
    if raise_inside:
        def boom(*a, **k):
            raise ValueError("shadow bug")
        kb.shadow_late_favorite = boom
    k = FakeKapp()
    kb.run_once(k)
    kb.shadow_late_favorite = real
    kb.SHADOW_LF_ON = True
    return k, rows()


on, on_rows = live_run(True)
off, off_rows = live_run(False)
bad, bad_rows = live_run(True, raise_inside=True)
check("live run: the weather tail is still ordered", [p["ticker"] for p in on.posts] == [f"KXHIGHNY-{day}-T30"], on.posts)
check("shadow on vs off: identical orders", on.posts == off.posts, (on.posts, off.posts))
check("shadow on vs off: identical API calls, no extra requests", on.calls == off.calls)
check("no order ever sent for a shadow market", not any(p["ticker"].startswith("KXFED") for p in on.posts))
check("shadow file has the two late favorites, not sports",
      sorted(r["ticker"] for r in on_rows) == ["KXFED-26DEC-T13", "KXFED-26DEC-T4"], on_rows)
check("shadow off: no shadow file", off_rows == [])
check("a crash inside the shadow does not change orders", bad.posts == off.posts)
check("a crash inside the shadow does not change API calls", bad.calls == off.calls)
check("late favorites are never candidates (YES above the live price range)",
      kb.YES_MAX < kb.SHADOW_LF_YES[0], kb.YES_MAX)
check("live settings unchanged", rules.WEATHER_TAILS_ONLY is True and kb.MAX_AT_RISK == 0.70)

# ---- 3. the sync carries the rows to the repo
import server  # noqa: E402
server.STATUS["state_restored"] = True
fresh()
server.kb.SHADOW_LF_FILE = kb.SHADOW_LF_FILE
kb.shadow_late_favorite(mk("KXFED-26DEC-T30", 94, 96, 3), {"series_cat": {}}, now)
out = server.sync({})
check("sync hands the shadow rows over and clears them",
      [r["ticker"] for r in out["shadow_lf_rows"]] == ["KXFED-26DEC-T30"] and not os.path.exists(kb.SHADOW_LF_FILE))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
