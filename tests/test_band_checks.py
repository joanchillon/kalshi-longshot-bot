import os, sys, tempfile, datetime as dt
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import edges

today = dt.date(2026, 12, 4)
def chk(ticker, cat, yes, title="Will it happen?"):
    st = {"series_cat": {ticker.split("-")[0]: {"c": cat, "f": "", "t": 9e12}}}
    m = {"ticker": ticker, "title": title, "event_ticker": ticker.rsplit("-", 1)[0]}
    return edges.check(m, yes, today, today, st, set(), fetch_category=lambda s: {"category": cat},
                       hours_left=20, days_left=1)

edges.check.poly_search = lambda q: {"events": []}
# band picks skip the tail checks (index, insider series words, Polymarket)
assert chk("KXINX-26DEC04-T6000", "Financials", 80) == (True, "mid_no_ok"), chk("KXINX-26DEC04-T6000", "Financials", 80)
assert chk("KXTRUMPSAY-26DEC04-X", "Politics", 75) == (True, "mid_no_ok")
# but touch markets and crypto ranges stay out
assert chk("KXBTCMAXM-26DEC31-T100", "Crypto", 80)[0] is False
assert chk("KXBTC-26DEC04-B90000", "Crypto", 60) == (False, "crypto_not_threshold")
# tails keep their checks
assert chk("KXINX-26DEC04-T6000", "Financials", 10) == (False, "financial_not_single_stock")
print("band checks ok")
# sports favorites: game lines at YES 50-70, 3h+ before the end, no odds key needed
import rules
def chk_s(ticker, yes, hours):
    st = {"series_cat": {ticker.split("-")[0]: {"c": "Sports", "f": "", "t": 9e12}}}
    m = {"ticker": ticker, "title": "Team A vs Team B", "event_ticker": ticker.rsplit("-", 1)[0]}
    return edges.check(m, yes, today, today, st, set(), fetch_category=lambda s: {"category": "Sports"},
                       hours_left=hours, days_left=1)
assert chk_s("KXCS2GAME-26DEC04TEAMATEAMB-TEAMA", 60, 10) == (True, "sports_fav_ok")
assert chk_s("KXCS2GAME-26DEC04TEAMATEAMB-TEAMA", 60, 2)[0] is False          # too close to the end
assert chk_s("KXCS2GAME-26DEC04TEAMATEAMB-TEAMA", 75, 10)[0] is False         # outside 50-70
assert chk_s("KXNBAPTS-26DEC04-PLAYER20", 60, 10)[0] is False                 # props stay off
print("sports favorites ok")
