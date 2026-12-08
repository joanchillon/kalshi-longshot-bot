import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""End to end: the live engine (real money mode) against a fake exchange, over many runs, with
fills, price spikes, a restart and a drawdown. Checks the money rules hold at every step
instead of testing one function at a time.
Run:  python tests/test_e2e.py"""
import ast, csv, datetime as dt, os, sys, tempfile, uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb  # noqa: E402
kb.DD_PEAK_SINCE = ""; kb.rules.WEATHER_TAILS_ONLY = False  # these tests cover the normal rules (all time peak, every type)
kb.MAX_PER_SETTLE_DATE = 1.0   # every fake market is on one date; the K2b cap has its own test (test_k2b_date_cap.py)
from lease_for_tests import grant; grant(kb)   # this test engine holds the lease
import edges  # noqa: E402
import rules  # noqa: E402
rules.WEATHER_MIDDLES_ON = rules.MID_NO_ON = True   # the full path with every rule on (paused rules included)
edges.MODEL_DROPS_UTC = ()   # the quiet window around model updates depends on the clock; off in tests

tmp = tempfile.mkdtemp()
for name in ("LOG_FILE", "EQUITY_FILE", "STATE_FILE", "PAUSE_FLAG", "SETTLE_FILE", "FILL_FILE",
             "FEATURE_FILE", "PICK_FILE", "CERTAIN_FILE", "CLV_FILE", "SCANLOG_FILE", "ORDERS_FILE", "METAR_FILE"):
    setattr(kb, name, os.path.join(tmp, name.lower() + ".csv"))
kb.DATA_DIR = tmp
kb.DRY_RUN = False
edges.check.poly_search = lambda q: {}


def wx(m, yes_mid, *a, **k):          # forecasts and station data need the network: say ok
    return True, "weather_ok"


for attr in ("state", "storms", "kget", "profile"):
    setattr(wx, attr, getattr(edges.weather_check, attr, None))
edges.weather_check = wx
edges.station_profile = lambda *a, **k: None
NOW = kb.now()


def iso(h):
    return (NOW + dt.timedelta(hours=h)).isoformat().replace("+00:00", "Z")


DAY = (NOW + dt.timedelta(hours=30)).strftime("%y%b%d").upper()
CITIES = ["NY", "CHI", "LAX", "MIA", "DEN", "TDAL", "TATL", "TBOS", "TSEA", "TPHX", "TLV", "AUS",
          "TMIN", "PHIL", "TDC", "TSFO", "THOU", "TSATX", "TNOLA", "TOKC"]


def market(t, yes_bid, yes_ask, vol=900, close_h=30):
    return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "yes_bid": yes_bid, "yes_ask": yes_ask,
            "volume_24h": vol, "close_time": iso(close_h), "title": t, "status": "active"}


class Exchange:
    def __init__(self, cash_c):
        self.cash, self.orders, self.pos, self.fills = cash_c, {}, {}, []
        self.markets = {}
        for c in CITIES:
            ev = f"KXHIGH{c}-{DAY}"
            for t, yb, ya in ((f"{ev}-B40.5", 2, 3), (f"{ev}-B42.5", 44, 46), (f"{ev}-B44.5", 74, 76),
                              (f"{ev}-B46.5", 14, 16), (f"{ev}-B48.5", 88, 90)):
                self.markets[t] = market(t, yb, ya)
        self.markets["KXGOVTSHUTDOWN-26DEC20"] = market("KXGOVTSHUTDOWN-26DEC20", 9, 10, 5000, 24 * 10)
        self.calls = []

    # ------------------------------------------------ api
    def req(self, method, path, params=None, body=None):
        self.calls.append((method, path))
        if path == "/portfolio/balance":
            if params and params.get("exchange_index") not in (None, 0):
                return {"balance": 0}
            return {"balance": self.cash, "portfolio_value": self.value()}
        if path.startswith("/series/") and path.endswith("candlesticks"):
            return {}
        if path.startswith("/series/"):
            s = path.split("/")[2]
            return {"series": {"category": "Politics" if "GOVT" in s else "Climate and Weather",
                               "fee_type": "quadratic"}}
        if path.endswith("/orderbook"):
            return {"orderbook": {"yes": [], "no": []}}
        if path.startswith("/markets/") and path.count("/") == 2:
            return {"market": self.markets[path.split("/")[2]]}
        if path == "/markets/trades":
            return {"trades": []}
        if path.startswith("/portfolio/orders/"):
            return {"order": {"status": "canceled", "fill_count": 0}}
        if method == "POST":
            return self.place(body)
        if method == "DELETE":
            self.orders.pop(path.split("/")[-1], None)
            return {}
        raise AssertionError(f"unexpected {method} {path}")

    def paged(self, path, key, params):
        if path == "/markets":
            return iter([dict(m) for m in self.markets.values()])
        if path == "/portfolio/positions":
            return iter([{"ticker": t, "position_fp": f"{-q:.2f}", "market_exposure_dollars": f"{c / 100:.2f}"}
                         for t, (q, c) in self.pos.items()])
        if path == "/portfolio/orders":
            return iter(list(self.orders.values()))
        if path == "/portfolio/fills":
            t = (params or {}).get("ticker")
            return iter([f for f in self.fills if not t or f["ticker"] == t])
        if path in ("/portfolio/settlements", "/markets/trades"):
            return iter([])
        raise AssertionError(path)

    # ------------------------------------------------ book keeping
    def value(self):
        return sum(q * (100 - (self.markets[t]["yes_bid"] + self.markets[t]["yes_ask"]) / 2)
                   for t, (q, c) in self.pos.items())

    def place(self, b):
        t = b["ticker"]
        assert t in self.markets, t
        no_price = 100 - round(float(b["price"]) * 100)
        count = float(b["count"])
        assert 1 <= no_price <= 99 and count >= 1, b
        if b.get("time_in_force") == "immediate_or_cancel":        # add on: fills now
            self._fill(t, no_price, count)
            return {"order_id": str(uuid.uuid4()), "fill_count": count}
        assert b.get("post_only"), "regular picks must be maker orders"
        assert no_price < 100 - self.markets[t]["yes_bid"], "a maker order would cross"
        oid = str(uuid.uuid4())
        self.orders[oid] = {"order_id": oid, "ticker": t, "no_price": no_price, "remaining_count": count,
                            "created_time": iso(0), "status": "resting"}
        return {"order_id": oid, "fill_count": 0}           # money leaves cash when it fills

    def _fill(self, t, no_price, count, held=False):
        if not held:
            self.cash -= int(no_price * count)
        q, c = self.pos.get(t, (0, 0))
        self.pos[t] = (q + count, c + int(no_price * count))
        self.fills.append({"fill_id": str(uuid.uuid4()), "ticker": t, "side": "no", "action": "buy",
                           "no_price": no_price, "count": count, "created_time": iso(-2)})

    def fill_all(self):
        for oid, o in list(self.orders.items()):
            self._fill(o["ticker"], o["no_price"], o["remaining_count"])
            del self.orders[oid]


def picks_by(ex):
    return set(ex.pos) | {o["ticker"] for o in ex.orders.values()}


def check_invariants(ex, label):
    held = picks_by(ex)
    tickers = [o["ticker"] for o in ex.orders.values()]
    assert len(tickers) == len(set(tickers)), f"{label}: two orders on one market"
    assert not (set(tickers) & set(ex.pos)) or label.startswith("after add"), f"{label}: order on a held market"
    for t in held:
        m = ex.markets[t]
        y = (m["yes_bid"] + m["yes_ask"]) / 2
        if t.startswith("KXHIGH"):
            assert 2 <= y <= 4.5 or 30 <= y <= 80 or t in ex_addon, f"{label}: {t} at YES {y} breaks the band"
    events = {}
    for t in held:
        ev = t.rsplit("-", 1)[0]
        y = (ex.markets[t]["yes_bid"] + ex.markets[t]["yes_ask"]) / 2
        band = "mid" if y >= 30 and t not in ex_addon else "tail"
        events.setdefault((ev, band), []).append(t)
    for k, ts in events.items():
        assert len(ts) == 1, f"{label}: two {k[1]} picks in {k[0]}: {ts}"
    per_city, per_series = {}, {}
    for t in held:
        s = t.split("-")[0]
        per_series[s] = per_series.get(s, 0) + 1
        c = edges.city_of(s)
        if c:
            per_city[c] = per_city.get(c, 0) + 1
    assert max(per_series.values(), default=0) <= kb.MAX_PER_SERIES, label
    assert max(per_city.values(), default=0) <= kb.MAX_PER_CITY, label
    equity = ex.cash + ex.value()
    at_risk = sum(c for q, c in ex.pos.values()) + sum(o["no_price"] * o["remaining_count"]
                                                     for o in ex.orders.values())
    assert at_risk <= kb.MAX_AT_RISK * equity + 100, f"{label}: {at_risk} at risk of {equity}"
    resting = sum(o["no_price"] * o["remaining_count"] for o in ex.orders.values())
    assert ex.cash - resting >= -1, f"{label}: orders need more cash than we have"
    for o in ex.orders.values():
        cost = o["no_price"] * o["remaining_count"]
        assert cost <= max(0.045 * equity, 100), f"{label}: one order costs {cost} of {equity}"


ex_addon = set()
ex = Exchange(25000)                       # $250
st0 = {"series_cat": {}}
kb.save_state(st0)

# run 1: picks go out
kb.run_once(ex)
check_invariants(ex, "run 1")
n1 = len(ex.orders)
assert n1 > 5, n1
assert not any(t.endswith("B46.5") or t.endswith("B48.5") for t in picks_by(ex)), "gap or above 80 pick"

# fills, then a second run: nothing new on held markets, no repeats
ex.fill_all()
kb.run_once(ex)
check_invariants(ex, "run 2")
for i in range(4):
    kb.run_once(ex)
    check_invariants(ex, f"run {3 + i}")
    ex.fill_all()

# a tail spikes to YES 20: one add-on, never two, never on a middle bracket
tail = next(t for t in ex.pos if t.endswith("B40.5"))
ex.markets[tail].update(yes_bid=20, yes_ask=22)
mid = next(t for t in ex.pos if t.endswith("B42.5"))
ex.markets[mid].update(yes_bid=70, yes_ask=72)
ex_addon.add(tail)
ex.cash += 20000                          # the add-on, like any pick, needs room under the 95% limit
before = len(ex.fills)
kb.run_once(ex)
adds = [f for f in ex.fills[before:] if f["ticker"] == tail]
assert len(adds) == 1, (adds, tail, ex.pos[tail])
assert not any(f["ticker"] == mid for f in ex.fills[before:]), "add-on on a middle bracket"
check_invariants(ex, "after add-on")

# restart: the engine's memory is wiped, then restored by merging (server.merge_state)
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")).read()
fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "merge_state")
ns = {}
exec(compile(ast.Module([fn], []), "server.py", "exec"), ns)
saved = kb.load_state()
kb.save_state({"peak_equity_c": 0})
before = len(ex.fills)
kb.run_once(ex)                             # self start with empty memory
assert not any(f["ticker"] == tail for f in ex.fills[before:]), "second add-on after a restart"
kb.save_state(ns["merge_state"](saved, kb.load_state()))
assert kb.load_state()["peak_equity_c"] >= saved["peak_equity_c"]
check_invariants(ex, "after add-on restart")

# every fill reaches the picks log (a restart may repeat rows; the GitHub sync drops repeats)
rows = {tuple(r) for r in list(csv.reader(open(kb.PICK_FILE)))[1:]}
assert {(f["ticker"], f["created_time"]) for f in ex.fills} <= {(r[1], r[0]) for r in rows}, "fill missing from picks log"

# drawdown: everything we hold collapses, the engine pauses and places nothing
for t in ex.pos:
    ex.markets[t].update(yes_bid=97, yes_ask=99)
st = kb.load_state()
st["peak_equity_c"] = max(st.get("peak_equity_c", 0), 25000)
kb.save_state(st)
n_orders = len(ex.orders)
kb.run_once(ex)
assert os.path.exists(kb.PAUSE_FLAG), "no pause after a 30% drop"
assert len(ex.orders) <= n_orders, "new picks while paused"
print("All end to end checks passed.")
