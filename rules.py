"""
Rule sets per market type.

Each market is sorted into a type, and each type has its own price range,
how close to the end the engine may still pick, and how far ahead it may pick.
The numbers come from what other Kapp engines measured (see README):

  weather       Base lowprob rule; forecasts can only veto (edges.py).
                Same day picks stop at 11am local (edges.py).
  financial     Index/FX/yield ranges: priced near efficiently, stop 2h before.
  published     Gas, diesel, TSA counts: slow moving published numbers.
  econ_release  CPI, jobs, Fed, GDP: efficiently priced, lost money for others. Skip.
  sports        Checked against the sportsbooks (edges.py), never live.
  crypto        Crypto and commodity price levels (need money in Kapp's crypto pot).
  skip          Politics, mentions, company news, 15 minute crypto: insider risk or proven losers.
  other         Everything else: the general rule.
"""

TYPES = {
    #               YES range   stop new picks this many   longest
    #               (cents)     hours before it ends      pick (days)
    # full year walk forward (Dec 2026): skipping 5-7c weather, elections only in their last
    # 3 days, no culture and no stocks, at 2.5% a pick: $100 -> $180 on the unseen half
    # (current rules $138) and $369 over the year ($286)
    # second sweep: weather only 2-5c (7-8.5c also cost money over the year), elections
    # until 2h before the end, at 3% a pick, no tight city cap: $100 -> $211 unseen half
    # (was $197), $569 over the year (was $365)
    # weather: cheap tails 2-4.5c (+0.6%, both halves) and the middle brackets 30-70c, which
    # the crowd prices too high (2F brackets at 34-54c won ~27%): resting NO there made +10%/+20%
    # last year (through-only fills, every quarter positive) and +8%/+7% the year before
    # 70-80c (cheap NO on a shaky favorite) made money in all four half-years of two years
    # (+38% last year, +53% the year before); 80-98c lost, so the band stops at 80
    "weather":      {"yes": (2, 80), "skip_yes": (4.6, 30), "cutoff_h": 6, "max_days": 2},
    # Dec 2026 real trade tape test (120 days, only picks that would really have filled):
    # these lost money once fills were real, because informed YES buyers are the ones who fill us
    # single stocks only (edges.py), same day only: full year real fills $100 -> $216 unseen
    # half (without: $211), $641 over the year ($569). Small sample (about 18 picks a year).
    "financial":    {"yes": (6, 20), "cutoff_h": 1, "max_days": 1},
    "published":    None,     # gas: filled picks -3.4% (both halves negative)
    "published_wk": None,     # too few picks, filled -1.5%
    "sports":       None,     # dropped: no edge in backtest or research (sportsbooks price games well)
    "crypto":       None,     # filled picks -1.0%
    "other":        None,
    # added from the 120 day all-category backtest (Nov 2026):
    "elections":    {"yes": (6, 20), "cutoff_h": 2, "max_days": 3},    # last 3 days: +11% filled, both halves
    "culture":      None,     # year test: better off
    "tech":         None,     # filled picks -7.7%
    # non-election politics: short-dated loses (under 7 days: -1.6% to -22.7%), but 7-60 days out
    # won 96% (+11.4% at 7-21d, +7.6% at 21-60d, 97 picks): only pick it a week or more ahead
    "politics":     {"yes": (6, 20), "cutoff_h": 168, "max_days": 14},   # filled picks +7.1% (both halves)
    "mentions":     None,     # -0.6%, and resolution disputes are common
    "econ_release": None,     # skip
    "skip":         None,     # skip
}

FINANCIAL = ("KXINX", "KXNASDAQ100", "KXUSDJPY", "KXEURUSD", "KXGBPUSD", "KXUSDCAD",
             "KXTNOTE", "KXTBOND", "KXDOW", "KXRUT")
PUBLISHED_DAILY = ("KXAAAGASD", "KXDIESELD", "KXAAAGAS", "KXDIESEL", "KXGAS")
PUBLISHED_WEEKLY = ("KXAAAGASW", "KXAAAGASM", "KXDIESELW", "KXTSAW", "KXTSA")
ECON_RELEASES = ("KXCPI", "KXCORECPI", "KXFED", "KXFEDDECISION", "KXRATECUT", "KXPAYROLLS",
                 "KXNONFARM", "KXUNRATE", "KXUNEMPLOY", "KXJOBLESS", "KXGDP", "KXPCE",
                 "KXPPI", "KXJOLTS", "KXRETAIL", "KXISM", "KXADP")
# Dropped after the 1 year backtest (Joan's call): company events lost 33%,
# HYPE daily, diesel and TSA were negative.
DROPPED = ("KXIPO", "KXACQ", "KXCEO", "KXNVDACEO", "KXCOMPANYACTION", "KXJOIN", "KXPUBLIC",
           "KXHYPE", "KXDIESEL", "KXTSA",
           "KXUST", "KXTNOTE", "KX10YR", "KX30YR", "KXALBUMEQUIV")   # yields and album sales: no edge

# "Touch" markets: YES if the price hits a level at ANY point in a period (monthly/yearly
# max or min). Touching is roughly twice as likely as ending past the level, and the crowd
# underprices that, so buying NO loses (-21% on crypto). Weather is excluded because
# series like KXHIGHTMIN are a city (Minneapolis), not a "minimum".
import re as _re
TOUCH = _re.compile(r"(MAXMON|MINMON|MAXM|MINM|MAXMM|MAXY|MINY|MAXW|MINW)$|^KX[A-Z]+(MAX|MIN)$")


WEATHER_PREFIXES = ("KXHIGH", "KXLOW", "KXRAIN", "KXSNOW", "KXTEMP", "KXWIND")


def is_touch(series, mtype=""):
    return mtype != "weather" and bool(TOUCH.search(series))


# the releases that move stocks and crypto hard; day traders sit these out
BIG_NEWS = ("KXCPI", "KXCORECPI", "KXFED", "KXFEDDECISION", "KXPAYROLLS", "KXNONFARM", "KXPCE")
NEWS_SENSITIVE = ("financial", "crypto")
CRYPTO = ("KXBTC", "KXETH", "KXSOL", "KXXRP", "KXDOGE", "KXWTI", "KXBRENT", "KXGOLD",
          "KXSILVER", "KXNATGAS", "KXCOPPER")
SKIP_CATEGORIES = {"companies"}
# single company numbers (point of sale growth, sales, deliveries): insiders can know early
COMPANY_SERIES_HINTS = ("POS", "SALES", "DELIVERIES", "EARNINGS", "REVENUE")


def classify(series, category=""):
    s, c = series.upper(), (category or "").lower()
    if s.endswith("15M") or "15M" in s:
        return "skip"                                     # every tested 15 min engine lost
    if s.startswith(WEATHER_PREFIXES) or "weather" in c:
        return "weather"
    if s.endswith(COMPANY_SERIES_HINTS):
        return "skip"
    if s.startswith(ECON_RELEASES):
        return "econ_release"
    if s.startswith(PUBLISHED_WEEKLY):
        return "published_wk"
    if s.startswith(PUBLISHED_DAILY):
        return "published"
    if s.startswith(FINANCIAL) or c == "financials":
        return "financial"
    if s.startswith(CRYPTO) or c in ("crypto", "commodities"):
        return "crypto"
    if c == "sports":
        return "sports"
    if c in SKIP_CATEGORIES:
        return "skip"
    if c == "elections":
        return "elections"
    if c == "politics":
        return "politics"
    if c == "mentions" or "MENTION" in s:
        return "mentions"
    if c == "entertainment":
        return "culture"
    if c in ("science and technology", "technology", "tech & science"):
        return "tech"
    if c == "economics":
        return "econ_release"                             # unlisted economics: treat as a release
    return "other"


# Cheap NO on shaky favorites outside weather (Dec 2026 niche search, 3 periods):
# YES 70-80c on every non-weather type except culture: +31%/+22%/+66% per $1 (1,789 picks);
# YES 50-70c except culture and mentions: +47%/+26%/+6% (757 picks). Added to the live engine:
# +27%/+15%/+16% total gains in the $100 sim. Picks from 1 hour to 14 days before the end.
MID_NO_TYPES = ("crypto", "econ_release", "elections", "financial", "mentions", "politics",
                "published", "published_wk", "tech")
MID_NO_CUTOFF_H = 1
MID_NO_MAX_DAYS = 14


def mid_no(mtype, yes_mid):
    """True for a non-weather cheap-NO pick on a shaky favorite (R1: 70-90c, R2: 50-70c).
    80-90c added Dec 3: +33%/+27%/+63% per $1, +12%/+2%/+6% total gains (bigger drops)."""
    if mtype not in MID_NO_TYPES or yes_mid is None:
        return False
    if 70 <= yes_mid <= 90:
        return True
    return 50 <= yes_mid < 70 and mtype != "mentions"


# Sports game favorites (added Dec 4): NO on a game's favorite at YES 50-70c, 3h+ before the
# market ends. Real trade tape: +22.4% / +21.9% per $1 last year (1,619 / 1,265 picks),
# +19.5% the year before (199); total gains +17% / +19% / +6% on top of the live rules.
SPORTS_FAV_YES = (50, 70)
SPORTS_FAV_MIN_H = 3
SPORTS_FAV_MAX_DAYS = 3


# Shadow test (Dec 4): these 6-20c tails earned about 0% per $1 (single stocks -7%/-1%,
# elections +1%/+6%). The engine still finds them but only logs them (scan_log decision
# "shadow_test") so their real results can be checked before switching them back on.
SHADOW_TAIL_TYPES = ("financial", "elections")

# Paused Dec 4 (test mode: logged as "shadow_test", not bought) until the clean last-year
# backtest is in. The cache fix showed the year before at -4.1% per $1 for weather middles
# (was +6.8%) and -58% for the politics band (was +15%). Open positions are left alone.
WEATHER_MIDDLES_ON = False
MID_NO_ON = False

# Joan, Dec 5 2026: buy only weather tails (YES under WEATHER_MID_C) until the clean sports and
# full backtests are in. Every other type is still found and logged (skip reason
# "weather_tails_only") but not bought, and weather add ons are off.
WEATHER_TAILS_ONLY = True


SPORTS_FAV_SKIP = ("KXDOTA2",)   # Dota 2 lost both halves of last year (-13% / -20% per $1)


def sports_fav(mtype, yes_mid, series=""):
    return (mtype == "sports" and yes_mid is not None and series.endswith(("GAME", "MATCH"))
            and not series.startswith(SPORTS_FAV_SKIP)
            and SPORTS_FAV_YES[0] <= yes_mid < SPORTS_FAV_YES[1])


def cheap_no(mtype, yes_mid, series=""):
    """Either cheap NO rule (non-weather band or sports favorites)."""
    return mid_no(mtype, yes_mid) or sports_fav(mtype, yes_mid, series)


def allows(mtype, yes_mid, hours_left=None, days_left=None, series=""):
    """(ok, reason) for the type's own price range and timing."""
    if sports_fav(mtype, yes_mid, series):
        if hours_left is not None and hours_left < SPORTS_FAV_MIN_H:
            return False, "sports_fav_too_close_to_end"
        if days_left is not None and days_left > SPORTS_FAV_MAX_DAYS:
            return False, "sports_fav_too_far_ahead"
        return True, "ok"
    if mid_no(mtype, yes_mid):
        if hours_left is not None and hours_left < MID_NO_CUTOFF_H:
            return False, f"type_{mtype}_too_close_to_end"
        if days_left is not None and days_left > MID_NO_MAX_DAYS:
            return False, f"type_{mtype}_too_far_ahead"
        return True, "ok"
    rule = TYPES.get(mtype)
    if rule is None:
        return False, f"type_{mtype}_skipped"
    lo, hi = rule["yes"]
    if not (lo <= yes_mid <= hi):
        return False, f"type_{mtype}_price"
    skip = rule.get("skip_yes")
    if skip and skip[0] <= yes_mid < skip[1]:
        return False, f"type_{mtype}_price_gap"
    if hours_left is not None and hours_left < rule["cutoff_h"]:
        return False, f"type_{mtype}_too_close_to_end"
    if days_left is not None and days_left > rule["max_days"]:
        return False, f"type_{mtype}_too_far_ahead"
    return True, "ok"
