"""Offline checks for the price models, weather calibration and pick sizing."""
import csv, datetime as dt, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests as _rq  # noqa: E402


def _offline(*a, **k):
    raise _rq.ConnectionError("offline test")


_rq.get = _rq.post = _offline   # tests never touch the network
_rq.Session.request = lambda self, *a, **k: _offline()
import edges, models

ok = True
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    ok = ok and cond

# ---- crypto
def fake_deribit(url, params):
    if "index_price" in url:
        return {"result": {"index_price": 90000.0}}
    return {"result": {"data": [[0, 50, 50, 50, 50.0]]}}       # DVOL 50%
st = {}
far = {"strike_type": "greater", "floor_strike": 100000}
near = {"strike_type": "greater", "floor_strike": 90500}
p_far = models.crypto_prob(far, "KXBTCD", 24, st, get=fake_deribit)
p_near = models.crypto_prob(near, "KXBTCD", 24, st, get=fake_deribit)
check("crypto far strike unlikely", p_far is not None and p_far < 0.10)
check("crypto near strike near coin flip", p_near is not None and 0.3 < p_near < 0.5)
check("crypto cache used", "BTC" in st.get("crypto_cache", {}))
p_long = models.crypto_prob(far, "KXBTCD", 72, {}, get=fake_deribit)
check("more time means more chance", p_long > p_far)
check("non crypto series ignored", models.crypto_prob(far, "KXHIGHNY", 24, {}, get=fake_deribit) is None)

# ---- stocks
def fake_yahoo(url, params):
    close = 6000.0 if "GSPC" in url else 16.0
    return {"chart": {"result": [{"timestamp": [1, 2], "indicators": {"quote": [{"close": [None, close]}]}}]}}
sp_far = models.stock_prob({"strike_type": "greater", "floor_strike": 6200}, "KXINX", 24, {}, get=fake_yahoo)
sp_near = models.stock_prob({"strike_type": "between", "floor_strike": 5975, "cap_strike": 6025}, "KXINXU", 6, {}, get=fake_yahoo)
check("stock far strike very unlikely", sp_far is not None and sp_far < 0.01)
check("stock range near spot is likely", sp_near is not None and sp_near > 0.4)
check("forex has no stock model", models.stock_prob({}, "KXUSDJPY", 24, {}, get=fake_yahoo) is None)

# ---- gas
html = ("<tr><td>Current Avg.</td><td>$3.145</td><td>$3.628</td><td>$3.984</td><td>$3.730</td><td>$2.545</td></tr>"
        "<tr><td>Yesterday Avg.</td><td>$3.150</td><td>$3.630</td><td>$3.990</td><td>$3.735</td><td>$2.550</td></tr>"
        "<tr><td>Week Ago Avg.</td><td>$3.180</td><td>$3.660</td><td>$4.010</td><td>$3.760</td><td>$2.560</td></tr>")
v = models.parse_aaa(html)
check("aaa parsed regular", v and abs(v["regular"][0] - 3.145) < 1e-9)
check("aaa parsed diesel", v and abs(v["diesel"][0] - 3.730) < 1e-9)
today = dt.date(2026, 12, 1)
up = {"strike_type": "greater", "floor_strike": 3.30}
p_gas = models.gas_prob(up, "KXAAAGAS", today + dt.timedelta(days=3), today, {}, fetch=lambda: html)
check("gas big jump unlikely", p_gas is not None and p_gas < 0.05)
check("gas same day skipped", models.gas_prob(up, "KXAAAGAS", today, today, {}, fetch=lambda: html) is None)

# ---- weather calibration
days = [dt.date(2026, 10, 1) + dt.timedelta(days=i) for i in range(20)]
MON = ["JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"]
events = [{"event_ticker": f"KXHIGHNY-{d.year % 100:02d}{MON[d.month-1]}{d.day:02d}",
           "markets": [{"expiration_value": "70"}]} for d in days]
kget = lambda path, params: {"events": events}
times, gfs, ecm = [], [], []
t = dt.datetime(2026, 10, 1)
while t < dt.datetime(2026, 10, 23):
    times.append(t.isoformat(timespec="minutes"))
    gfs.append(67.0)          # GFS runs 3F cold
    ecm.append(71.0)          # ECMWF runs 1F warm
    t += dt.timedelta(hours=1)
fake_prev = lambda url, params: {"hourly": {"time": times,
    "temperature_2m_previous_day1_gfs_seamless": gfs,
    "temperature_2m_previous_day1_ecmwf_ifs025": ecm}}
check("event date parsed", edges._event_day("KXHIGHNY-26OCT05") == dt.date(2026, 10, 5))
cal = edges.calibrate("KXHIGHNY", {}, kget, get=fake_prev)
check("gfs bias +3", abs(cal.get("gfs", 0) - 3.0) < 1e-9)
check("ecmwf bias -1", abs(cal.get("ecmwf", 0) + 1.0) < 1e-9)
few = edges.calibrate("KXHIGHNY", {}, lambda p, q: {"events": events[:5]}, get=fake_prev)
check("too few days means no bias", "gfs" not in few)

# ---- settlement rounding
import random
random.seed(1)
cvals = [edges._rhu(c * 1.8 + 32) for c in [random.randint(10, 30) for _ in range(30)]]
fake_c = lambda path, params: {"events": [{"event_ticker": f"KXHIGHNY-26OCT{i+1:02d}",
                                           "markets": [{"expiration_value": str(v)}]} for i, v in enumerate(cvals)]}
prof = edges.station_profile("KXHIGHNY", {}, fake_c)
check("whole Celsius station detected", prof["whole_c"] and prof["n"] == 30)
fvals = list(range(50, 80))
fake_f = lambda path, params: {"events": [{"event_ticker": f"KXHIGHNY-26OCT{i+1:02d}",
                                           "markets": [{"expiration_value": str(v)}]} for i, v in enumerate(fvals)]}
check("normal station not flagged", not edges.station_profile("KXHIGHNY", {}, fake_f)["whole_c"])
check("impossible bin found", edges.impossible_yes({"strike_type": "between", "floor_strike": 56, "cap_strike": 56}, prof))
check("possible bin kept", not edges.impossible_yes({"strike_type": "between", "floor_strike": 55, "cap_strike": 56}, prof))
check("rounding probs sum to 1", abs(sum(edges.value_probs(61, 2.5, True).values()) - 1) < 1e-6)
edges.weather_check.kget = fake_c
ok_, why_ = edges.check({"ticker": "KXHIGHNY-30DEC03-B56", "strike_type": "between", "floor_strike": 56,
                         "cap_strike": 56}, 15, None, dt.date(2030, 12, 1), {}, set(),
                        fetch_category=lambda s: {"category": "Climate and Weather", "fee_type": "quadratic"})
check("impossible bin pick even outside the weather price band", ok_ and why_ == "weather_impossible_value")
edges.weather_check.kget = None

# ---- weather side and size tilts
def fake_arch(url, params):
    days = [dt.date(2021, 1, 1) + dt.timedelta(days=i) for i in range(5 * 365)]
    return {"daily": {"time": [d.isoformat() for d in days],
                      "temperature_2m_max": [60.0 for _ in days]}}
nst = {}
nrm = edges.normal_temp("KXHIGHTLV", dt.date(2026, 12, 5), nst, get=fake_arch)
check("normal temp from archive", nrm is not None and abs(nrm - 60) < 1e-6)
check("low series finds the city's station", edges.station_for("KXLOWTLV") is not None)
check("hot bin flagged", edges.weather_side({"strike_type": "between", "floor_strike": 66, "cap_strike": 67}, 60) == "hot")
check("cold bin flagged", edges.weather_side({"strike_type": "between", "floor_strike": 52, "cap_strike": 53}, 60) == "cold")
check("above X far over normal is hot", edges.weather_side({"strike_type": "greater", "floor_strike": 70}, 60) == "hot")
check("below X is never hot", edges.weather_side({"strike_type": "less", "cap_strike": 50}, 60) == "cold")
check("dry high above/below 6c sized up", edges.weather_size_mult("KXHIGHTLV", "KXHIGHTLV-26DEC05-T70", 6) == 2.25)
check("humid range sized down", edges.weather_size_mult("KXHIGHNY", "KXHIGHNY-26DEC05-B55.5", 9) == 0.5)

check("rainy overcast day sized down", edges.conditions_mult({"rain": 0.4, "cloud": 90}) == 0.5)
check("dry clear day sized up", edges.conditions_mult({"rain": 0.0, "cloud": 10}) == 1.25)
fake_fc = lambda url, params: {"daily": {"precipitation_sum": [0.3], "cloud_cover_mean": [85]}}
cond = edges.day_conditions("KXHIGHNY", dt.date(2026, 12, 3), {}, get=fake_fc)
check("forecast conditions read", cond and cond["rain"] == 0.3 and cond["cloud"] == 85)

# ---- being faster
check("model update window", edges.in_news_window("weather", "KXHIGHNY", dt.datetime(2026, 12, 1, 15, 40, tzinfo=dt.timezone.utc)) is not None)
check("quiet otherwise", edges.in_news_window("weather", "KXHIGHNY", dt.datetime(2026, 12, 1, 13, 0, tzinfo=dt.timezone.utc)) is None)
check("YES pressure seen", edges.yes_pressure({"orderbook": {"yes": [[9, 300]], "no": [[90, 50]]}}))
check("no pressure", not edges.yes_pressure({"orderbook": {"yes": [[9, 100]], "no": [[90, 500]]}}))
fp_book = {"orderbook_fp": {"yes_dollars": [["0.0700", "100"], ["0.0900", "300"]],
                            "no_dollars": [["0.8800", "40"], ["0.9000", "50"]]}}
check("book features read orderbook_fp (A3)",
      edges.book_features(fp_book) == {"book_yes_top3": 400, "book_no_top3": 90, "book_ratio": 4.44})
check("book features old shape", edges.book_features({"orderbook": {"yes": [[9, 300]], "no": [[90, 50]]}})
      == {"book_yes_top3": 300, "book_no_top3": 50, "book_ratio": 6.0})
check("book features empty", edges.book_features({}) == {"book_yes_top3": "", "book_no_top3": "", "book_ratio": ""})
check("yes_pressure unchanged on orderbook_fp (strategy change needs Joan)", not edges.yes_pressure(fp_book))
_real = edges.high_so_far
import zoneinfo
today_lv = dt.datetime.now(dt.timezone.utc).astimezone(zoneinfo.ZoneInfo("America/Los_Angeles")).date()
edges.high_so_far = lambda series, state, get=None: 75.0
check("high already past bracket", edges.same_day_reading_check({"strike_type": "between", "floor_strike": 70, "cap_strike": 71}, "KXHIGHTLV", today_lv, {}) == "certain_no")
edges.high_so_far = _real

# ---- alarms
fake_alert = lambda url, params: {"features": [{"properties": {"event": "Severe Thunderstorm Warning"}}]}
check("storm warning seen", edges.severe_weather("KXHIGHTATL", {}, get=fake_alert) == "Severe Thunderstorm Warning")
check("minor alert ignored", edges.severe_weather("KXHIGHTATL", {}, get=lambda u, p: {"features": [{"properties": {"event": "Frost Advisory"}}]}) is None)

# ---- sizing
check("weather at 92c sizes within the cap", edges.SIZE_MIN <= edges.pick_fraction("weather", 92) <= edges.SIZE_MAX)
check("sports starts at the floor", abs(edges.pick_fraction("sports", 90) - edges.SIZE_MIN) < 1e-9)
bad = {"sports": [60, -6.0]}           # lost 10c per pick on 60 picks
check("losing type drops to floor", abs(edges.pick_fraction("sports", 90, bad) - edges.SIZE_MIN) < 1e-9)
good = {"other": [100, 5.0]}
check("flat sizing ignores track record", edges.pick_fraction("other", 85, good) == edges.pick_fraction("other", 85))
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "s.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["settled_time","ticker","result","yes_count","no_count","cost_c","revenue_c","fee_c","profit_c","outcome"])
        w.writerow(["x","KXHIGHNY-26OCT05-B70","no","0","3","270","300","0","30","win"])
        w.writerow(["x","KXHIGHNY-26OCT06-B70","yes","0","3","270","0","0","-270","loss"])
    s = edges.type_stats(path, {})
    check("type stats counted", s.get("weather", [0])[0] == 2 and abs(s["weather"][1] - (-0.8)) < 1e-6)

print("All model checks passed." if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
