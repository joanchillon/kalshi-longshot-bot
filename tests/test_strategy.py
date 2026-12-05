import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""Offline test of the engine's decision logic with fake market data.
Run:  python tests/test_strategy.py
No API key or network needed."""

import datetime as dt
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import engine as kb
kb.DD_PEAK_SINCE = ""; kb.rules.WEATHER_TAILS_ONLY = False  # these tests cover the normal rules (all time peak, every type)
import rules
# these tests are about the engine's mechanics, so let the generic test markets through
rules.TYPES["other"] = {"yes": (5, 20), "cutoff_h": 4, "max_days": 7}
rules.TYPES["sports"] = {"yes": (6, 20), "cutoff_h": 4, "max_days": 7}   # dropped live, still tested  # noqa: E402

tmp = tempfile.mkdtemp()
kb.LOG_FILE = os.path.join(tmp, "log.csv")
kb.EQUITY_FILE = os.path.join(tmp, "equity.csv")
kb.STATE_FILE = os.path.join(tmp, "state.json")
kb.PAUSE_FLAG = os.path.join(tmp, "PAUSED.flag")
kb.SETTLE_FILE = os.path.join(tmp, "settlements.csv")
kb.DATA_DIR = tmp
kb.DRY_RUN = True
kb.edges.check.poly_search = lambda q: {}       # no network in tests

now = kb.now()


def iso(hours):
    return (now + dt.timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


MARKETS = [
    {"ticker": "KXA-30DEC01-X", "event_ticker": "KXA-30DEC01", "yes_bid": 8, "yes_ask": 10,
     "volume_24h": 5000, "close_time": iso(30), "title": "good lowprob"},
    {"ticker": "KXA-30DEC01-Y", "event_ticker": "KXA-30DEC01", "yes_bid": 6, "yes_ask": 8,
     "volume_24h": 5000, "close_time": iso(30), "title": "same event, must skip"},
    {"ticker": "KXB-30DEC02-Z", "event_ticker": "KXB-30DEC02", "yes_bid_dollars": "0.1200",
     "yes_ask_dollars": "0.1400", "volume_24h": 900, "close_time": iso(60),
     "title": "dollar price fields"},
    {"ticker": "KXC-1", "event_ticker": "KXC", "yes_bid": 5, "yes_ask": 12,
     "volume_24h": 9000, "close_time": iso(30), "title": "wide spread, skip"},
    {"ticker": "KXD-1", "event_ticker": "KXD", "yes_bid": 40, "yes_ask": 42,
     "volume_24h": 9000, "close_time": iso(30), "title": "not a lowprob, skip"},
    {"ticker": "KXNFLTD-30DEC03KCLAR-P1-1", "event_ticker": "KXNFLTD-30DEC03KCLAR",
     "yes_bid": 9, "yes_ask": 10, "volume_24h_fp": "8000.00", "close_time": iso(40),
     "title": "player TD, first pick on this game"},
    {"ticker": "KXNFLFIRSTTD-30DEC03KCLAR-P1", "event_ticker": "KXNFLFIRSTTD-30DEC03KCLAR",
     "yes_bid": 9, "yes_ask": 10, "volume_24h_fp": "8000.00", "close_time": iso(40),
     "title": "same game other series, must skip"},
    {"ticker": "KXNEWS-30DEC04-A", "event_ticker": "KXNEWS-30DEC04", "yes_bid": 10, "yes_ask": 11,
     "previous_yes_bid": 4, "volume_24h": 9000, "close_time": iso(40),
     "title": "jumped since yesterday, must skip"},
    {"ticker": "KXLIVE-30DEC04-A", "event_ticker": "KXLIVE-30DEC04", "yes_bid": 10, "yes_ask": 11,
     "expected_expiration_time": iso(2), "volume_24h": 9000, "close_time": iso(40),
     "title": "settles in 2 hours, must skip"},
    {"ticker": "KXBTCD-30DEC05-T1", "event_ticker": "KXBTCD-30DEC05", "exchange_index": 2,
     "yes_bid": 9, "yes_ask": 10, "volume_24h": 9000, "close_time": iso(40),
     "title": "crypto shard with no money, must skip"},
    {"ticker": "KXMVE-1", "event_ticker": "KXMVE", "yes_bid": 8, "yes_ask": 9,
     "volume_24h": 9000, "close_time": iso(30), "title": "parlay, skip"},
]


class FakeKapp:
    def req(self, method, path, params=None, body=None):
        if path == "/portfolio/balance":
            if params and params.get("exchange_index") not in (None, 0):
                return {"balance": 0}            # money only on shard 0
            return {"balance": 4900}
        raise AssertionError(f"unexpected call {method} {path}")

    def paged(self, path, key, params):
        if path == "/markets":
            return iter(MARKETS)
        if path == "/portfolio/positions":
            return iter([])
        if path == "/portfolio/settlements":
            return iter([
                {"ticker": "KXW-1", "market_result": "no", "no_count": 3, "no_total_cost": 270,
                 "yes_total_cost": 0, "revenue": 300, "fee_cost_dollars": "0.02",
                 "settled_time": iso(-20)},
                {"ticker": "KXL-1", "market_result": "yes", "no_count": 3, "no_total_cost": 270,
                 "yes_total_cost": 0, "revenue": 0, "settled_time": iso(-30)},
            ])
        if path == "/portfolio/orders":
            return iter([{"order_id": "o1", "ticker": "KXOLD-1", "created_time": iso(-6),
                          "no_price": 90, "remaining_count": 2}])
        raise AssertionError(path)


kb.run_once(FakeKapp())

with open(kb.LOG_FILE) as f:
    log = f.read()
assert "would_buy_no,KXA-30DEC01-X" in log
assert "KXA-30DEC01-Y" not in log
assert "would_buy_no,KXB-30DEC02-Z" in log
for skipped in ("KXC-1", "KXD-1", "KXMVE-1", "KXNEWS-30DEC04-A", "KXLIVE-30DEC04-A", "KXBTCD-30DEC05-T1"):
    assert skipped not in log, skipped
assert "would_cancel,KXOLD-1" in log
assert "KXNFLTD-30DEC03KCLAR-P1-1" in log
assert "KXNFLFIRSTTD-30DEC03KCLAR-P1" not in log, "same game twice"

with open(kb.SETTLE_FILE) as f:
    settled = f.read()
assert "KXW-1" in settled and ",win" in settled and ",loss" in settled
kb.run_once(FakeKapp())                      # second run must not duplicate
with open(kb.SETTLE_FILE) as f:
    assert f.read().count("KXW-1") == 1
print("\nAll checks passed.")
