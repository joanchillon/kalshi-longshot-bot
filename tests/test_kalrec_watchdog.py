"""kalrec phase 1 watchdog: fresh = 2 recorder cycles + grace, ALARMA.txt and DISK_LOW fail at once, the
uploader must have run in the last 2.5 h, and the ping goes to <url>/fail with the reasons or to the base URL."""
import datetime as dt, json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "recorder"))
import watchdog as W

NOW = 1_800_000_000.0
root = tempfile.mkdtemp()


def touch(rel, age_s, text="x"):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)
    os.utime(p, (NOW - age_s, NOW - age_s))


def uploader(age_s, failed=0):
    os.makedirs(os.path.join(root, "state"), exist_ok=True)
    t = dt.datetime.fromtimestamp(NOW - age_s, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    json.dump({"last_run": t, "last_result": {"failed": failed}}, open(os.path.join(root, "state", "uploader.json"), "w"))


assert any("never ran" in p for p in W.check(root, NOW))
assert any("rec_publica: no data folder" in p for p in W.check(root, NOW))
touch("data/rec_publica/latido.txt", 60)
touch("data/portwatch/latido.txt", 3600)
uploader(1800)
iso = lambda age_s: dt.datetime.fromtimestamp(NOW - age_s, dt.timezone.utc).isoformat()
status = lambda flow, **kw: touch(f"data/{flow}/status.json", 5, json.dumps(kw))
# phase 2 flows: lip_recorder and hourly_wx by the last good scan in status.json, kbook by its newest file
missing = W.check(root, NOW)
assert sorted(missing) == ["hourly_wx: no data folder", "kbook: no data folder", "lip_recorder: no data folder"], missing
status("lip_recorder", version="v2.2", last_ok_end_utc=iso(200), error=None)
status("hourly_wx", version="v1", last_ok_end_utc=iso(30), error=None, end_utc="2027-06-01T19:30:00+00:00")
touch("data/kbook/book/20261209/book_a.jsonl.gz", 200)
assert W.check(root, NOW) == [], W.check(root, NOW)
# status.json is rewritten every scan even when the scan fails: only the last GOOD scan counts (600 s: 22 min)
status("lip_recorder", version="v2.2", last_ok_end_utc=iso(1300), error="HTTPError 500")
assert W.check(root, NOW) == []
status("lip_recorder", version="v2.2", last_ok_end_utc=iso(1330), error="HTTPError 500")
assert W.check(root, NOW) == ["lip_recorder: last good scan (status.json) 22 min old (limit 22 min)"], W.check(root, NOW)
status("lip_recorder", version="v2.2", last_ok_end_utc=None, error="x")
assert W.check(root, NOW) == ["lip_recorder: no good scan yet"], W.check(root, NOW)
status("lip_recorder", version="v2.2", last_ok_end_utc=iso(200), error=None)
# hourly_wx: 60 s cycle (limit 4 min); after its end_utc it stopped on purpose and is no longer watched
status("hourly_wx", version="v1", last_ok_end_utc=iso(250), end_utc="2027-06-01T19:30:00+00:00")
assert W.check(root, NOW) == ["hourly_wx: last good scan (status.json) 4 min old (limit 4 min)"], W.check(root, NOW)
status("hourly_wx", version="v1", last_ok_end_utc=iso(9 * 86400), end_utc=iso(8 * 86400))
assert W.check(root, NOW) == []
touch("data/kbook/book/20261209/book_a.jsonl.gz", 1330)
assert W.check(root, NOW) == ["kbook: newest file 22 min old (limit 22 min)"], W.check(root, NOW)
touch("data/kbook/book/20261209/book_a.jsonl.gz", 200)
assert W.check(root, NOW) == [], W.check(root, NOW)

# one missed cycle is fine, two are a fail (600 s cycle: limit 2*600+120)
touch("data/rec_publica/latido.txt", 1300)
assert W.check(root, NOW) == []
touch("data/rec_publica/latido.txt", 1330)
assert [p for p in W.check(root, NOW) if p.startswith("rec_publica: latido.txt")], W.check(root, NOW)
touch("data/rec_publica/latido.txt", 60)
# portwatch: 6 h cycle, fail after 12 h + grace
touch("data/portwatch/latido.txt", 12 * 3600 + 200)
assert [p for p in W.check(root, NOW) if p.startswith("portwatch:")]
touch("data/portwatch/latido.txt", 3600)

# ALARMA.txt fails at once, even with a fresh latido
touch("data/rec_publica/ALARMA.txt", 10, "2026-12-09T10:00:00Z dos ciclos seguidos sin datos; parado\n")
assert W.check(root, NOW) == ["rec_publica: ALARMA.txt 2026-12-09T10:00:00Z dos ciclos seguidos sin datos; parado"]
os.remove(os.path.join(root, "data", "rec_publica", "ALARMA.txt"))

# a new flow folder without latido.txt: newest file, default 5 min cycle
touch("data/book_wx/2026-12-09/a.jsonl.gz", 500)
assert W.check(root, NOW) == []
touch("data/book_wx/2026-12-09/a.jsonl.gz", 800)
assert [p for p in W.check(root, NOW) if p.startswith("book_wx: newest file")]
touch("data/book_wx/2026-12-09/b.jsonl.gz", 30)
assert W.check(root, NOW) == []

# DISK_LOW, a late uploader and failed uploads
touch("state/DISK_LOW", 10)
assert W.check(root, NOW) == ["DISK_LOW"]
os.remove(os.path.join(root, "state", "DISK_LOW"))
uploader(3 * 3600)
assert [p for p in W.check(root, NOW) if p.startswith("uploader: last run")]
uploader(600, failed=2)
assert W.check(root, NOW) == ["uploader: 2 uploads failed in the last run"]
uploader(600)

# ping: base URL when fine, /fail with the reasons otherwise; POST only to the healthchecks URL given
sent = []


class R:
    def read(self):
        return b"OK"


def opener(req, timeout):
    sent.append((req.full_url, req.get_method(), req.data))
    return R()


URL = "https://hc-ping.example/abc"
assert W.ping(URL, [], opener) == "ok" and sent[-1][:2] == (URL, "POST")
assert W.ping(URL + "/", ["DISK_LOW", "x"], opener) == "fail"
assert sent[-1] == (URL + "/fail", "POST", b"DISK_LOW\nx")
print("ok: watchdog freshness (latido, last good scan in status.json, end of campaign), ALARMA, DISK_LOW, uploader and ping")
