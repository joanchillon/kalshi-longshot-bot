"""Offline test of the bot's decision logic with fake market data.
Run:  python tests/test_strategy.py
No API key or network needed."""

import datetime as dt
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import kalshi_bot as kb  # noqa: E402

tmp = tempfile.mkdtemp()
kb.LOG_FILE = os.path.join(tmp, "log.csv")
kb.EQUITY_FILE = os.path.join(tmp, "equity.csv")
kb.STATE_FILE = os.path.join(tmp, "state.json")
kb.PAUSE_FLAG = os.path.join(tmp, "PAUSED.flag")
kb.DRY_RUN = True

now = kb.now()


def iso(hours):
    return (now + dt.timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


MARKETS = [
    {"ticker": "KXA-30DEC01-X", "event_ticker": "KXA-30DEC01", "yes_bid": 8, "yes_ask": 10,
     "volume_24h": 5000, "close_time": iso(30), "title": "good longshot"},
    {"ticker": "KXA-30DEC01-Y", "event_ticker": "KXA-30DEC01", "yes_bid": 6, "yes_ask": 8,
     "volume_24h": 5000, "close_time": iso(30), "title": "same event, must skip"},
    {"ticker": "KXB-30DEC02-Z", "event_ticker": "KXB-30DEC02", "yes_bid_dollars": "0.1200",
     "yes_ask_dollars": "0.1400", "volume_24h": 900, "close_time": iso(60),
     "title": "dollar price fields"},
    {"ticker": "KXC-1", "event_ticker": "KXC", "yes_bid": 5, "yes_ask": 12,
     "volume_24h": 9000, "close_time": iso(30), "title": "wide spread, skip"},
    {"ticker": "KXD-1", "event_ticker": "KXD", "yes_bid": 40, "yes_ask": 42,
     "volume_24h": 9000, "close_time": iso(30), "title": "not a longshot, skip"},
    {"ticker": "KXMVE-1", "event_ticker": "KXMVE", "yes_bid": 8, "yes_ask": 9,
     "volume_24h": 9000, "close_time": iso(30), "title": "parlay, skip"},
]


class FakeKalshi:
    def req(self, method, path, params=None, body=None):
        if path == "/portfolio/balance":
            return {"balance": 4900}
        raise AssertionError(f"unexpected call {method} {path}")

    def paged(self, path, key, params):
        if path == "/markets":
            return iter(MARKETS)
        if path == "/portfolio/positions":
            return iter([])
        if path == "/portfolio/orders":
            return iter([{"order_id": "o1", "ticker": "KXOLD-1", "created_time": iso(-6),
                          "no_price": 90, "remaining_count": 2}])
        raise AssertionError(path)


kb.run_once(FakeKalshi())

with open(kb.LOG_FILE) as f:
    log = f.read()
assert "would_buy_no,KXA-30DEC01-X" in log
assert "KXA-30DEC01-Y" not in log
assert "would_buy_no,KXB-30DEC02-Z" in log
for skipped in ("KXC-1", "KXD-1", "KXMVE-1"):
    assert skipped not in log, skipped
assert "would_cancel,KXOLD-1" in log
print("\nAll checks passed.")
