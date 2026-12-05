import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Weather tails only mode (Joan, Dec 5 2026), the 70% at risk cap and the drawdown peak restart.
Run:  python tests/test_weather_tails_only.py   (offline, no keys)"""
import datetime as dt, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402
import rules  # noqa: E402
import server  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


check("live settings: weather tails only", rules.WEATHER_TAILS_ONLY is True)
check("live settings: at most 70% of equity at risk", kb.MAX_AT_RISK == 0.70)
check("live settings: drawdown peak restarted", bool(kb.DD_PEAK_SINCE))
check("live settings: 30% drawdown pause unchanged", kb.DRAWDOWN_PAUSE == 0.30)
check("live settings: weather middles and the cheap NO band stay off",
      rules.WEATHER_MIDDLES_ON is False and rules.MID_NO_ON is False)

# ---- drawdown peak
st = {"peak_equity_c": 28749}
check("first reading after the restart becomes the drawdown peak", kb.drawdown_peak(st, 19660) == 19660)
check("all time peak is kept for the record", st["peak_equity_c"] == 28749)
check("drawdown peak rises with equity", kb.drawdown_peak(st, 21000) == 21000)
check("drawdown peak never falls", kb.drawdown_peak(st, 15000) == 21000)
check("same restart time does not reset again", kb.drawdown_peak(st, 16000) == 21000)
check("still pauses at 30% below the new peak", 14600 < (1 - kb.DRAWDOWN_PAUSE) * kb.drawdown_peak(st, 14600))
_since = kb.DD_PEAK_SINCE
kb.DD_PEAK_SINCE = ""
check("empty DD_PEAK_SINCE uses the all time peak", kb.drawdown_peak(dict(st), 19660) == 28749)
kb.DD_PEAK_SINCE = _since
m = server.merge_state({"dd_peak_c": 21000, "dd_peak_since": _since}, {"dd_peak_c": 19700, "dd_peak_since": _since})
check("restart merge keeps the higher drawdown peak", m["dd_peak_c"] == 21000)

# ---- entries: only weather tails are bought, under the 70% cap
tmp = tempfile.mkdtemp()
for name in ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "SCANLOG_FILE"):
    setattr(kb, name, os.path.join(tmp, name.lower()))
kb.DATA_DIR = tmp
kb.DRY_RUN = True
kb.edges.check.poly_search = lambda q: {}
kb.edges.check = lambda m, *a, **k: (True, "ok")              # pretend every market passes its type checks
kb.edges.in_news_window = lambda *a, **k: None
kb.opening_mid = lambda *a, **k: None
rules.TYPES["other"] = {"yes": (2, 80), "cutoff_h": 4, "max_days": 7}
kb.SCANLOG_TYPES = tuple(kb.SCANLOG_TYPES) + ("other",)   # so the skip shows in scan_log
now = kb.now()


def iso(h):
    return (now + dt.timedelta(hours=h)).isoformat().replace("+00:00", "Z")


day = (now + dt.timedelta(hours=20)).strftime("%y%b%d").upper()
MARKETS = [
    {"ticker": f"KXHIGHNY-{day}-T30", "event_ticker": f"KXHIGHNY-{day}", "yes_bid": 2, "yes_ask": 4,
     "volume_24h": 1000, "close_time": iso(20), "title": "weather tail"},
    {"ticker": f"KXHIGHCHI-{day}-B40.5", "event_ticker": f"KXHIGHCHI-{day}", "yes_bid": 39, "yes_ask": 41,
     "volume_24h": 5000, "close_time": iso(20), "title": "weather middle"},
    {"ticker": "KXA-30DEC01-X", "event_ticker": "KXA-30DEC01", "yes_bid": 8, "yes_ask": 10,
     "volume_24h": 5000, "close_time": iso(30), "title": "non weather tail"},
]
calls = []


class FakeKapp:
    def req(self, method, path, params=None, body=None):
        calls.append((method, path))
        if method in ("POST", "PUT"):
            raise AssertionError("practice mode must not post")
        if path == "/portfolio/balance":
            return {"balance": 10000, "portfolio_value": 0}
        raise RuntimeError("offline")

    def paged(self, path, key, params):
        if path == "/markets":
            return iter(MARKETS)
        if path in ("/portfolio/positions", "/portfolio/orders", "/portfolio/settlements",
                    "/portfolio/fills", "/markets/trades"):
            return iter([])
        raise AssertionError(path)


kb.save_state({"peak_equity_c": 30000, "series_cat": {}})       # old high peak: no pause after the restart
kb.run_once(FakeKapp())
log = open(kb.LOG_FILE).read() if os.path.exists(kb.LOG_FILE) else ""
scan = open(kb.SCANLOG_FILE).read() if os.path.exists(kb.SCANLOG_FILE) else ""
check("not paused by the old all time peak", not os.path.exists(kb.PAUSE_FLAG))
check("weather tail is bought", f"would_buy_no,KXHIGHNY-{day}-T30" in log, log[-400:])
check("weather middle is not bought", "KXHIGHCHI" not in log)
check("non weather pick is not bought", "would_buy_no,KXA-30DEC01-X" not in log)
check("non weather pick is logged as weather_tails_only", "weather_tails_only" in scan, scan[-400:])
check("add ons skipped while tails only", not any(p.startswith("/portfolio/positions/") for _, p in calls))

# the cap: with 70% already at risk nothing new is placed
kb.MAX_AT_RISK = 0.70
kb.save_state({"peak_equity_c": 10000, "series_cat": {}})
open(kb.LOG_FILE, "w").close()


class FullKapp(FakeKapp):
    def req(self, method, path, params=None, body=None):
        if path == "/portfolio/balance":
            return {"balance": 3000, "portfolio_value": 7000}      # equity 100, 70 already at risk
        return super().req(method, path, params, body)

    def paged(self, path, key, params):
        if path == "/portfolio/positions":
            return iter([{"ticker": "KXHIGHMIA-26DEC04-T90", "position_fp": "-100.00",
                          "market_exposure_dollars": "70.00"}])
        return super().paged(path, key, params)


kb.run_once(FullKapp())
log = open(kb.LOG_FILE).read()
check("nothing new once 70% of equity is at risk", "would_buy_no" not in log, log[-300:])

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
