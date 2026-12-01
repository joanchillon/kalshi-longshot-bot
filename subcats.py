"""Finer labels for series, for reports: weather -> high temp / low temp / rain, etc."""
import re

RULES = [
    # nature
    (r"^KXHIGH", "Weather", "High temperature"),
    (r"^KXLOW", "Weather", "Low temperature"),
    (r"^KX(RAIN|PRECIP)", "Weather", "Rain"),
    (r"^KXSNOW", "Weather", "Snow"),
    (r"^KX(HURR|TORNADO|WIND|STORM)", "Weather", "Storms and wind"),
    # crypto
    (r"MAXMON$|MINMON$|MAXY$|MINY$|MAXM$|MINM$|MAX$", "Crypto & markets", "Touch: hits a high/low this month/year"),
    (r"^KX(BTC|ETH|SOL|XRP|DOGE|HYPE|BNB|SHIBA|ZEC|ADA|LTC|AVAX)", "Crypto", None),
    (r"^KX(FDV|RWAMCAP|CRYPTORETURN|COINBASE)", "Crypto", "Crypto other"),
    # commodities
    (r"^KX(GOLD|SILVER|COPPER|PLAT)", "Commodities", "Metals"),
    (r"^KX(WTI|BRENT|NATGAS|HOIL|TTF)", "Commodities", "Oil and natural gas"),
    (r"^KX(COCOA|COFFEE|SUGAR|WHEAT|SOYBEAN|CORN|LCATTLE)", "Commodities", "Farm goods"),
    (r"^KX(ERCOT|PJM|MISO|CAISO)", "Commodities", "Electricity prices"),
    # official numbers
    (r"^KXAAAGAS(D|CD)[A-Z]{2}$", "Official numbers", "Gas price by state (daily)"),
    (r"^KXAAAGASD$", "Official numbers", "Gas price US (daily)"),
    (r"^KX(AAAGAS|GAS)", "Official numbers", "Gas price weekly/monthly"),
    (r"^KXDIESEL", "Official numbers", "Diesel price"),
    (r"^KXTSA", "Official numbers", "TSA travelers"),
    # financial
    (r"^KX(INX|NASDAQ|DJI|FTSE|KOSPI|TSX|IBOV|SP500|DAX|NIKKEI)", "Stocks", "Stock indexes"),
    (r"^KX(USD|EUR|GBP|AUD|NZD|DXY|DOL)", "FX & rates", "Currencies"),
    (r"^KX(UST|TNOTE|10YR|30YR|2YR)", "FX & rates", "Treasury yields"),
    (r"(CC|FT)$|^KX(UBERTRIPS|DASHORDERS|SPOTIFYMAU|TESLAPROD|METAHEADCOUNT|STREAM|FOOTWEAR)", "Company data", "Sales, foot traffic, users"),
    (r"APP$", "Company data", "App store rankings"),
    (r"^KX(IPO|ACQ|CEO|NVDACEO|COMPANYACTION|JOIN|PUBLIC)", "Company events", "IPOs, deals, CEOs"),
    (r"GAME$|MATCH$", "Sports", "Game winners"),
    (r"PRICE$", "Sports", "Ticket and event prices"),
]


def label(series, mtype=""):
    for pat, group, sub in RULES:
        if re.search(pat, series):
            if group == "Crypto" and sub is None:
                coin = re.match(r"^KX([A-Z]+?)(D|E|150|PRICE)?$", series)
                kind = "daily above/below" if series.endswith("D") else "range or price"
                return "Crypto", f"{(coin.group(1) if coin else series[2:])} {kind}"
            return group, sub
    if mtype == "financial" and re.match(r"^KX[A-Z]{1,5}$", series):
        return "Stocks", "Single stocks (TSLA, AMZN, ...)"
    if mtype == "sports":
        return "Sports", "Other sports"
    return "Other", series
