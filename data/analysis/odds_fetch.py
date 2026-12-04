"""Download free historical soccer odds (football-data.co.uk) into data/research/odds/.
Run from the World analysis workflow: script = data/analysis/odds_fetch.py"""
import os, time, requests

OUT = "data/research/odds"
BASE = "https://www.football-data.co.uk"
MAIN = "E0 E1 E2 E3 EC SC0 SC1 SC2 SC3 D1 D2 I1 I2 SP1 SP2 F1 F2 N1 B1 P1 T1 G1".split()
SEASONS = ["2324", "2425", "2526", "2627"]
NEW = "ARG AUT BRA CHN DNK FIN IRL JPN MEX NOR POL ROU RUS SWE SWZ USA".split()

os.makedirs(OUT, exist_ok=True)
log = []
def get(url, path):
    for i in range(3):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and len(r.content) > 200:
                open(path, "wb").write(r.content); log.append(f"ok {url} {len(r.content)}"); return
            log.append(f"{r.status_code} {url}"); return
        except Exception as e:
            log.append(f"err {url} {e}"); time.sleep(3)

for s in SEASONS:
    for c in MAIN:
        get(f"{BASE}/mmz4281/{s}/{c}.csv", f"{OUT}/{c}_{s}.csv")
for c in NEW:
    get(f"{BASE}/new/{c}.csv", f"{OUT}/{c}.csv")
open(f"{OUT}/fetch_log.txt", "w").write("\n".join(log) + "\n")
print("\n".join(log))
