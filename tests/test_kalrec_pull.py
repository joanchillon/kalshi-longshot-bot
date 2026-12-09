"""kalrec phase 1 PC pull: only tars with their .sha256, sha256 checked, extracted under <flow>/<day>/, never
overwrites (same content skipped, different content kept as .conflict-<sha8>), and the 7 day alarm."""
import datetime as dt, hashlib, io, json, os, sys, tarfile, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "recorder_pull"))
import pull as P


def mktar(files, gz=False):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz" if gz else "w") as t:
        for n, data in files.items():
            ti = tarfile.TarInfo(n); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


PAR = "https://objectstorage.example/p/TOKEN/n/ns/b/kalshi-rec/o/"
store = {}


def put(name, data, sha=None):
    store[name] = data
    if sha is not False:
        store[name + ".sha256"] = ((sha or hashlib.sha256(data).hexdigest()) + "  x.tar\n").encode()


def get(url):
    assert url.startswith(PAR)
    rest = url[len(PAR):]
    if rest.startswith("?"):
        return json.dumps({"objects": [{"name": n} for n in sorted(store)]}).encode()
    import urllib.parse
    return store[urllib.parse.unquote(rest)]


dest = tempfile.mkdtemp()
NOW = dt.datetime(2026, 12, 9, 12, tzinfo=dt.timezone.utc)
put("rec_publica/2026-12-09/rec_publica_20261209T10.tar", mktar({"2026-12-08.jsonl": b"a\n"}))
put("portwatch/2026-12-09/portwatch_20261209T10.tar", mktar({"x.json": b"{}"}), sha="0" * 64)   # bad sha
put("portwatch/2026-12-09/portwatch_20261209T11.tar", mktar({"y.json": b"{}"}), sha=False)      # no .sha256 yet
assert P.pull(PAR, dest, get, NOW) == 1
assert open(os.path.join(dest, "rec_publica", "2026-12-09", "2026-12-08.jsonl"), "rb").read() == b"a\n"
assert not os.path.exists(os.path.join(dest, "portwatch", "2026-12-09", "x.json"))
assert not os.path.exists(os.path.join(dest, "portwatch", "2026-12-09", "y.json"))

# a later tar with the same file and other content: the first copy stays, the new one is a conflict copy
put("rec_publica/2026-12-09/rec_publica_20261209T12.tar", mktar({"2026-12-08.jsonl": b"CHANGED\n", "z.jsonl": b"z"}))
put("portwatch/2026-12-09/portwatch_20261209T10.tar", mktar({"x.json": b"{}"}))   # fixed sha now
P.pull(PAR, dest, get, NOW)
day = os.path.join(dest, "rec_publica", "2026-12-09")
assert open(os.path.join(day, "2026-12-08.jsonl"), "rb").read() == b"a\n"
conf = [f for f in os.listdir(day) if ".conflict-" in f]
assert conf == ["2026-12-08.jsonl.conflict-" + hashlib.sha256(b"CHANGED\n").hexdigest()[:8]], conf
assert os.path.exists(os.path.join(dest, "portwatch", "2026-12-09", "x.json"))

# unsafe member names are refused (nothing of that tar is written, even its safe members), it is a problem of that
# object only: the tars after it still come down, the heartbeat is written, and next run it is not tried again
put("rec_publica/2026-12-10/rec_publica_20261210T00.tar", mktar({"ok_first.txt": b"1", "../evil.txt": b"x"}))
put("rec_publica/2026-12-10/rec_publica_20261210T01.tar.gz", mktar({"after.jsonl": b"after"}, gz=True))
os.remove(os.path.join(dest, "latido.txt"))
assert P.pull(PAR, dest, get, NOW) == 1
assert not os.path.exists(os.path.join(dest, "rec_publica", "evil.txt"))
assert not os.path.exists(os.path.join(dest, "rec_publica", "2026-12-10", "ok_first.txt"))
assert open(os.path.join(dest, "rec_publica", "2026-12-10", "after.jsonl"), "rb").read() == b"after"
assert "problems=1" in open(os.path.join(dest, "latido.txt")).read()
st = json.load(open(os.path.join(dest, "_pull_state.json")))
assert st["bad"]["rec_publica/2026-12-10/rec_publica_20261210T00.tar"]["final"]
assert P.pull(PAR, dest, get, NOW) == 0, "an unsafe tar was counted again"

# a NAME_CLASH left in the bucket (its .sha256 belongs to other content): retried MAX_TRIES runs, reported once
# as a problem when it is given up, then skipped quietly; the rest keeps coming down
put("portwatch/2026-12-10/portwatch_20261210T05.tar.gz", mktar({"c.json": b"{}"}, gz=True), sha="1" * 64)
codes = [P.pull(PAR, dest, get, NOW) for _ in range(P.MAX_TRIES + 2)]
assert codes == [1] * P.MAX_TRIES + [0, 0], codes
assert not os.path.exists(os.path.join(dest, "portwatch", "2026-12-10", "c.json"))

# the daily MANIFEST is checked and saved as it is, next to that day's files
man = b'{"day": "2026-12-09", "files": []}'
put("rec_publica/2026-12-09/MANIFEST_2026-12-09.json", man)
assert P.pull(PAR, dest, get, NOW) == 0
assert open(os.path.join(dest, "rec_publica", "2026-12-09", "MANIFEST_2026-12-09.json"), "rb").read() == man

# nothing new for more than 7 days: ALARMA.txt; something new again: resolved
assert P.pull(PAR, dest, get, NOW + dt.timedelta(days=8)) == 2
assert os.path.exists(os.path.join(dest, "ALARMA.txt"))
put("rec_publica/2026-12-17/rec_publica_20261217T12.tar", mktar({"n.jsonl": b"n"}))
assert P.pull(PAR, dest, get, NOW + dt.timedelta(days=8)) == 0
assert not os.path.exists(os.path.join(dest, "ALARMA.txt"))
assert "TOKEN" not in open(os.path.join(dest, "_pull_state.json")).read() + open(os.path.join(dest, "latido.txt")).read()
print("ok: pull reads .tar and .tar.gz, checks sha256, never overwrites, one bad object never blocks the rest, saves the MANIFEST and alarms after 7 days")
