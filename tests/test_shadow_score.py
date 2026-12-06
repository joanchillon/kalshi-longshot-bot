import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "analysis"))
import shadow_late_favorites_score as s

# offline: two strikes of one event (count as one event), one other event that lost, one unsettled
rows = [{"ticker": "KXBTCD-26DEC0617-T1", "category": "Crypto", "would_pay_c": "95"},
        {"ticker": "KXBTCD-26DEC0617-T2", "category": "Crypto", "would_pay_c": "96"},
        {"ticker": "KXCPI-26DEC-T3", "category": "Economics", "would_pay_c": "97"},
        {"ticker": "KXX-1-A", "category": "Politics", "would_pay_c": "95"}]
res = {"KXBTCD-26DEC0617-T1": "yes", "KXBTCD-26DEC0617-T2": "yes", "KXCPI-26DEC-T3": "no"}
pm, pe, counts = s.score(rows, get_result=res.get)
assert counts == {"pending": 1, "void": 0, "error": 0, "duplicates": 0}, counts
assert len(pm) == 3 and len(pe) == 2, (len(pm), len(pe))
assert abs(s.fee_c(95) - 0.4) < 1e-9                       # ceil(0.07*5*.95*.05*100) = 2c over 5 contracts
btc = [e for e in pe if e["event"] == "KXBTCD-26DEC0617"][0]
assert btc["roi"] > 0 and not btc["loss"]
cpi = [e for e in pe if e["cat"] == "Economics"][0]
assert cpi["loss"] and cpi["roi"] < -0.99
text = s.report(pm, pe, counts)
assert "events: 2" in text and "| Crypto | 1 | 2 |" in text and "Not trustworthy" not in text, text

# a market logged twice (e.g. after a restart) counts once, at its first row's price
dup = [{"time": "2026-12-07T10:00:00+00:00", "ticker": "KXA-1-B", "category": "Crypto", "would_pay_c": "97"},
       {"time": "2026-12-07T09:00:00+00:00", "ticker": "KXA-1-B", "category": "Crypto", "would_pay_c": "95"}]
pm, pe, counts = s.score(dup, get_result=lambda t: "yes")
assert counts["duplicates"] == 1 and len(pm) == 1 and abs(pm[0]["cost"] - 95.4) < 1e-9, (counts, pm)

# a market that could not be read is an error, never "not settled yet"; voided ones are left out
mixed = [{"ticker": "KXE-1-A", "category": "Crypto", "would_pay_c": "95"},
         {"ticker": "KXV-1-A", "category": "Crypto", "would_pay_c": "95"},
         {"ticker": "KXY-1-A", "category": "Crypto", "would_pay_c": "95"}]
pm, pe, counts = s.score(mixed, get_result={"KXE-1-A": "error", "KXV-1-A": "void", "KXY-1-A": "yes"}.get)
assert counts == {"pending": 0, "void": 1, "error": 1, "duplicates": 0} and len(pm) == 1, counts
assert "Not trustworthy yet: 1 market(s)" in s.report(pm, pe, counts)


# the lookup itself, against a fake Kalshi: 404 on /markets falls through to /historical; a
# server that keeps failing or does not know the ticker gives "error", not None
class R:
    def __init__(self, code, result=None):
        self.status_code, self.ok, self._r = code, code < 400, result

    def json(self):
        return {"market": {"result": self._r}}


def fake(answers):
    def get(url, timeout=None):
        for key, resp in answers.items():           # first matching key wins: list /historical/ first
            if key in url:
                return resp
        raise AssertionError(url)
    return get


import requests  # noqa: E402
_real_get, _real_sleep = requests.get, s.time.sleep
s.time.sleep = lambda x: None
try:
    requests.get = fake({"/historical/": R(200, "no"), "/markets/": R(404)})
    assert s.fetch_result("KXOLD-1-A") == "no"
    requests.get = fake({"/historical/": R(404), "/markets/": R(404)})
    assert s.fetch_result("NOPE-1-A") == "error"
    requests.get = fake({"/markets/": R(200, "")})
    assert s.fetch_result("KXOPEN-1-A") is None
    requests.get = fake({"/markets/": R(200, "void")})
    assert s.fetch_result("KXVOID-1-A") == "void"
    requests.get = fake({"/historical/": R(503), "/markets/": R(503)})
    assert s.fetch_result("KXDOWN-1-A") == "error"
finally:
    requests.get, s.time.sleep = _real_get, _real_sleep
# one row per logged ticker with what Kalshi said (duplicates dropped; unknown -> error)
import csv as _csv, tempfile as _tmp  # noqa: E402
dest = os.path.join(_tmp.mkdtemp(), "r.csv")
logged = [{"time": "t1", "ticker": "KXA-1-B", "category": "Crypto", "would_pay_c": "95"},
          {"time": "t2", "ticker": "KXA-1-B", "category": "Crypto", "would_pay_c": "97"},
          {"time": "t3", "ticker": "KXB-1-C", "category": "Economics", "would_pay_c": "96"},
          {"time": "t4", "ticker": "KXC-1-D", "category": "Economics", "would_pay_c": "96"}]
s.write_results(s.first_rows(logged), {"KXA-1-B": "yes", "KXB-1-C": None}, dest)
got = list(_csv.DictReader(open(dest, encoding="utf-8")))
assert [(r["ticker"], r["result"], r["would_pay_c"]) for r in got] == \
    [("KXA-1-B", "yes", "95"), ("KXB-1-C", "open", "96"), ("KXC-1-D", "error", "96")], got
assert all(r["checked_at"] and r["event"] for r in got)
print("All shadow score checks passed.")
