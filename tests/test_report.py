"""Standard backtest report: today's live filters and the three fill scenarios."""
import os, sys, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("report", os.path.join(ROOT, "data", "analysis", "report.py"))
R = importlib.util.module_from_spec(spec); spec.loader.exec_module(R)
R.CAL = {"all": {"touched only": {"orders": 65, "contracts_filled": 0.5}}}

base = dict(ticker="KXEPLGAME-26DEC05ARSCHE-ARS", event="E", series="KXEPLGAME", type="sports",
            entry="2026-12-01T10:00:00", yes_mid="60", no_price="39", fee="0", result="no",
            hours_left="10", mid_m6h="58", vol24="100", live="True", f0_touch="1", f0_through="2")
assert R.keep(base)
assert not R.keep(dict(base, series="KXDOTA2GAME"))                                   # Dota skipped
assert not R.keep(dict(base, type="financial", series="KXAAPL", yes_mid="10"))        # test mode tail
assert not R.keep(dict(base, type="politics", series="KXPOL", yes_mid="80", mid_m6h="50"))  # band surge
assert R.keep(dict(base, type="politics", series="KXPOL", yes_mid="80", mid_m6h="70"))
assert not R.keep(dict(base, type="weather", series="KXHIGHNY", yes_mid="3", vol24="2500"))
assert not R.keep(dict(base, result=""))                                               # unsettled

touched = dict(base, f0_through="")
none = dict(base, f0_through="", f0_touch="")
assert [R.weight(touched, s) for s in ("optimistic", "realistic", "conservative")] == [1.0, 0.5, 0.0]
assert [R.weight(base, s) for s in ("optimistic", "realistic", "conservative")] == [1.0, 1.0, 1.0]
assert R.weight(none, "optimistic") == 0.0
s = R.stats([base, dict(base, ticker="B", result="yes")], "realistic", boot=20)
assert s["filled"] == 2 and abs(s["per1"] - ((61 / 39) - 1) / 2) < 1e-9
print("report ok")

# live vetoes rebuilt from series, dates and recorded prices
band = dict(base, type="crypto", series="KXBTCD", ticker="KXBTCD-26DEC05-B95000", yes_mid="80", mid_m6h="78")
assert not R.keep(band)                                                    # crypto range in the band
assert R.keep(dict(band, ticker="KXBTCD-26DEC05-T95000"))                  # threshold is fine
assert not R.keep(dict(base, type="politics", series="KXTRUMPSAY", yes_mid="10"))   # insider words
assert not R.keep(dict(base, type="politics", series="KXPOL", yes_mid="10", mid_24h_ago="4"))  # recent move
assert not R.keep(dict(base, type="politics", series="KXPOL", yes_mid="10", mid_first="5"))    # rose since open
assert R.keep(dict(base, type="politics", series="KXPOL", yes_mid="10", mid_first="9", mid_24h_ago="9", hours_left="200", days_left="8.5"))
assert not R.keep(dict(base, days_left="5"))                               # sports favorites: 3 days max
print("report vetoes ok")
