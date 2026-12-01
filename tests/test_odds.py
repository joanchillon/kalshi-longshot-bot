"""Pinnacle is used alone when present; stale books are ignored. No network."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import edges  # noqa: E402

edges.ODDS_API_KEY = "test"
now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
old_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).isoformat()
start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)).isoformat()


class Resp:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


def book(key, a, b, upd=now_iso):
    return {"key": key, "markets": [{"key": "h2h", "last_update": upd,
            "outcomes": [{"name": "A", "price": a}, {"name": "B", "price": b}]}]}


calls = []
edges.requests.get = lambda url, params=None, **k: (calls.append(params), Resp([
    {"commence_time": start, "bookmakers": [book("pinnacle", 1.25, 5.0), book("draftkings", 1.6, 2.5)]},
]))[1]
g = edges.fetch_odds("americanfootball_nfl", {})[0]
assert g["src"] == "pinnacle" and abs(g["probs"]["B"] - 0.2) < 1e-6, g
assert "pinnacle" in calls[0]["bookmakers"]

edges.requests.get = lambda url, params=None, **k: Resp([
    {"commence_time": start, "bookmakers": [book("pinnacle", 1.25, 5.0, upd=old_iso),
                                            book("draftkings", 1.6, 2.5)]}])
g = edges.fetch_odds("basketball_nba", {})[0]
assert g["src"] == "avg" and abs(g["probs"]["B"] - 0.39) < 0.01, g   # stale Pinnacle ignored
print("All odds checks passed.")
