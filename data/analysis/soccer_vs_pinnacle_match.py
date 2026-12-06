import json, csv, re, glob, difflib, datetime as dt, collections, unicodedata
from zoneinfo import ZoneInfo
OD = "/home/claude/kalshi-longshot-bot/data/research/odds/"
MAP = {"KXEPLGAME": "E0", "KXEFLCHAMPIONSHIPGAME": "E1", "KXEFLL1GAME": "E2", "KXLALIGAGAME": "SP1", "KXLALIGA2GAME": "SP2",
       "KXSERIEAGAME": "I1", "KXSERIEBGAME": "I2", "KXBUNDESLIGAGAME": "D1", "KXLIGUE1GAME": "F1", "KXEREDIVISIEGAME": "N1",
       "KXLIGAPORTUGALGAME": "P1", "KXSUPERLIGGAME": "T1", "KXBELGIANPLGAME": "B1", "KXSCOTTISHPREMGAME": "SC0",
       "KXMLSGAME": "USA", "KXBRASILEIROGAME": "BRA", "KXLIGAMXGAME": "MEX", "KXJLEAGUEGAME": "JPN", "KXEKSTRAKLASAGAME": "POL",
       "KXARGPREMDIVGAME": "ARG", "KXENGNLGAME": "EC"}
UK = ZoneInfo("Europe/London")
def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|cf|sc|ac|afc|cd|club|de|the|united|utd|city|real|sporting|athletic|atletico)\b", " ", s)
    return re.sub(r"[^a-z]", "", s)
games = collections.defaultdict(list)       # code -> list of (date, home, away, odds dict, kickoff_utc, result)
def fl(v):
    try: return float(v)
    except: return None
for code in set(MAP.values()):
    for f in glob.glob(OD + code + "_*.csv") + glob.glob(OD + code + ".csv"):
        for r in csv.DictReader(open(f, encoding="utf-8-sig", errors="ignore")):
            home = r.get("HomeTeam") or r.get("Home"); away = r.get("AwayTeam") or r.get("Away")
            d = r.get("Date"); t = r.get("Time") or "15:00"
            if not home or not d: continue
            try:
                day = dt.datetime.strptime(d, "%d/%m/%Y")
            except ValueError:
                try: day = dt.datetime.strptime(d, "%d/%m/%y")
                except ValueError: continue
            try:
                hh, mm = map(int, t.split(":"))
            except ValueError:
                hh, mm = 15, 0
            ko = day.replace(hour=hh, minute=mm, tzinfo=UK).astimezone(dt.timezone.utc)
            ph, pd, pa = fl(r.get("PSCH")), fl(r.get("PSCD")), fl(r.get("PSCA"))
            if not (ph and pd and pa): continue
            games[code].append({"day": day.date(), "home": home, "away": away, "nh": norm(home), "na": norm(away),
                                "odds": (ph, pd, pa), "ko": ko.timestamp(), "res": r.get("FTR") or r.get("Res")})
print({k: len(v) for k, v in games.items()})
MON = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
ev = collections.defaultdict(list)
for l in open("/home/claude/mkt/soccer.jsonl"):
    m = json.loads(l)
    if m["series"] in MAP: ev[m["event_ticker"]].append(m)
def sim(a, b):
    if not a or not b: return 0
    if a in b or b in a: return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()
out = []; stat = collections.Counter()
for e, ms in ev.items():
    mm = re.search(r"-(\d\d)([A-Z]{3})(\d\d)", e)
    if not mm: stat["nodate"] += 1; continue
    kd = dt.date(2000 + int(mm.group(1)), MON[mm.group(2)], int(mm.group(3)))
    teams = [m for m in ms if not m["ticker"].endswith("-TIE")]
    tie = [m for m in ms if m["ticker"].endswith("-TIE")]
    if len(teams) != 2: stat["not2"] += 1; continue
    names = [norm(m.get("yes_sub_title") or "") for m in teams]
    best = None
    for g in games[MAP[ms[0]["series"]]]:
        if abs((g["day"] - kd).days) > 1: continue
        s1 = sim(names[0], g["nh"]) + sim(names[1], g["na"]); s2 = sim(names[0], g["na"]) + sim(names[1], g["nh"])
        s, order = max((s1, 0), (s2, 1))
        if not best or s > best[0]: best = (s, order, g)
    if not best or best[0] < 1.2: stat["nomatch"] += 1; continue
    s, order, g = best
    ph, pd, pa = g["odds"]; inv = [1 / ph, 1 / pd, 1 / pa]; tot = sum(inv)
    fair = {"H": inv[0] / tot, "D": inv[1] / tot, "A": inv[2] / tot}
    roles = ["H", "A"] if order == 0 else ["A", "H"]
    for m, role in zip(teams, roles):
        out.append({"ticker": m["ticker"], "arch": m["arch"], "series": m["series"], "close_time": m["close_time"], "role": role,
                    "fair": fair[role], "ko": g["ko"], "result": m["result"], "fd_res": g["res"], "match": round(s, 2), "vol": m["vol"]})
    for m in tie:
        out.append({"ticker": m["ticker"], "arch": m["arch"], "series": m["series"], "close_time": m["close_time"], "role": "D",
                    "fair": fair["D"], "ko": g["ko"], "result": m["result"], "fd_res": g["res"], "match": round(s, 2), "vol": m["vol"]})
    stat["ok"] += 1
print(stat, len(out))
# sanity: does the football-data result agree with the Kalshi result?
agree = sum(1 for o in out if (o["fd_res"] == o["role"]) == (o["result"] == "yes")); print("result agreement", agree, len(out))
json.dump(out, open("/home/claude/mkt/soccer_matched.json", "w"))
