"""kalrec phase 1 uploader: object names are never reused (if-none-match, 412 = already there, changed files go up
as .rev<n> in a new object), only quiet files are packed, the tar and .sha256 match, the 3 GB disk floor stops
packing and writes DISK_LOW, failed uploads stay pending, and only uploaded files older than 21 days are deleted."""
import datetime as dt, hashlib, io, json, os, sys, tarfile, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "recorder"))
import uploader as U


class FakeBucket:
    """Like the bucket with if-none-match: * — an existing name is never replaced; there is no delete."""
    def __init__(self):
        self.objects, self.meta, self.calls, self.fail = {}, {}, [], False

    def put(self, name, path, sha256):
        self.calls.append(name)
        if self.fail:
            raise RuntimeError("network down")
        if name in self.objects:
            return "exists"
        self.objects[name] = open(path, "rb").read()
        self.meta[name] = sha256
        return "created"

    def head_sha256(self, name):
        return self.meta.get(name)


def write(path, text, age_min):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8", newline="").write(text)
    t = NOW.timestamp() - age_min * 60
    os.utime(path, (t, t))


def members(blob):
    with tarfile.open(fileobj=io.BytesIO(blob)) as t:
        return {m.name: t.extractfile(m).read().decode() for m in t.getmembers()}


BIG = lambda _p: 40e9
NOW = dt.datetime(2026, 12, 9, 10, 5, tzinfo=dt.timezone.utc)
root = tempfile.mkdtemp()
d = os.path.join(root, "data")
write(os.path.join(d, "rec_publica", "2026-12-08.jsonl"), "a\n", 600)
write(os.path.join(d, "rec_publica", "2026-12-09.jsonl"), "b\n", 5)          # still being written
write(os.path.join(d, "rec_publica", "latido.txt"), "x", 200)                # never packed
write(os.path.join(d, "rec_publica", "ALARMA.txt"), "x", 200)                # never packed
write(os.path.join(d, "portwatch", "20261209T0615Z.json"), "{}", 230)
b = FakeBucket()
assert U.run(root, b, now=NOW, free=BIG) == 0
assert sorted(b.objects) == ["portwatch/2026-12-09/portwatch_20261209T10.tar", "portwatch/2026-12-09/portwatch_20261209T10.tar.sha256",
                             "rec_publica/2026-12-09/rec_publica_20261209T10.tar", "rec_publica/2026-12-09/rec_publica_20261209T10.tar.sha256"], sorted(b.objects)
tar = b.objects["rec_publica/2026-12-09/rec_publica_20261209T10.tar"]
assert members(tar) == {"2026-12-08.jsonl": "a\n"}
want = b.objects["rec_publica/2026-12-09/rec_publica_20261209T10.tar.sha256"].decode().split()
assert want == [hashlib.sha256(tar).hexdigest(), "rec_publica_20261209T10.tar"], want
assert os.listdir(os.path.join(root, "outbox", "rec_publica", "2026-12-09")) == []   # local tar removed once uploaded
st = json.load(open(os.path.join(root, "state", "uploader.json")))
assert st["last_run"] == "2026-12-09T10:05:00Z" and all(o["status"] == "uploaded" for o in st["objects"].values())

# same hour again: nothing new, nothing put
n = len(b.calls)
assert U.run(root, b, now=NOW, free=BIG) == 0 and len(b.calls) == n

# the day file closes later; a file already uploaded changes: new object, member .rev1, the old object untouched
NOW = NOW + dt.timedelta(hours=2)
write(os.path.join(d, "rec_publica", "2026-12-09.jsonl"), "b\nc\n", 90)
write(os.path.join(d, "rec_publica", "2026-12-08.jsonl"), "a\nLATE\n", 90)
U.run(root, b, now=NOW, free=BIG)
new = b.objects["rec_publica/2026-12-09/rec_publica_20261209T12.tar"]
assert members(new) == {"2026-12-08.jsonl.rev1": "a\nLATE\n", "2026-12-09.jsonl": "b\nc\n"}, members(new)
assert members(b.objects["rec_publica/2026-12-09/rec_publica_20261209T10.tar"]) == {"2026-12-08.jsonl": "a\n"}
assert len(b.calls) == len(set(b.calls)), "a name was put twice"

# a second pack in the same hour gets a new name (_2), never the same one
write(os.path.join(d, "portwatch", "20261209T1215Z.json"), "{1}", 80)
U.run(root, b, now=NOW, free=BIG)
write(os.path.join(d, "portwatch", "20261209T1216Z.json"), "{2}", 80)
U.run(root, b, now=NOW, free=BIG)
assert "portwatch/2026-12-09/portwatch_20261209T12.tar" in b.objects and "portwatch/2026-12-09/portwatch_20261209T12_2.tar" in b.objects

# upload fails: stays pending with its local tar, next run uploads it; a 412 counts as done and nothing is replaced
write(os.path.join(d, "portwatch", "20261209T1217Z.json"), "{3}", 80)
b.fail = True
NOW = NOW + dt.timedelta(hours=1)
assert U.run(root, b, now=NOW, free=BIG) == 1
st = json.load(open(os.path.join(root, "state", "uploader.json")))
pend = [k for k, o in st["objects"].items() if o["status"] == "pending"]
assert pend == ["portwatch/2026-12-09/portwatch_20261209T13.tar"], pend
assert os.path.exists(os.path.join(root, "outbox", *pend[0].split("/")))
b.fail = False
ours = open(os.path.join(root, "outbox", *pend[0].split("/")), "rb").read()
b.objects[pend[0]] = ours                       # an earlier run got it in but the state was not saved
b.meta[pend[0]] = hashlib.sha256(ours).hexdigest()
n = len(b.objects)
assert U.run(root, b, now=NOW, free=BIG) == 0
assert b.objects[pend[0]] == ours and pend[0] + ".sha256" in b.objects and len(b.objects) == n + 1

# 412 with OTHER content under our name (state file lost and a name came out again): the bucket copy is left
# alone, ours goes up as _2 with a .sha256 that names it, and the files point to the new object (NAME_CLASH)
write(os.path.join(d, "portwatch", "20261209T1218Z.json"), "{5}", 80)
NOW = NOW + dt.timedelta(hours=1)
clash = "portwatch/2026-12-09/portwatch_20261209T14.tar"
b.objects[clash], b.meta[clash] = b"someone else", hashlib.sha256(b"someone else").hexdigest()
assert U.run(root, b, now=NOW, free=BIG) == 0
assert b.objects[clash] == b"someone else", "an existing object was overwritten"
moved = "portwatch/2026-12-09/portwatch_20261209T14_2.tar"
assert members(b.objects[moved]) == {"20261209T1218Z.json": "{5}"}
assert b.objects[moved + ".sha256"].decode().split() == [hashlib.sha256(b.objects[moved]).hexdigest(), "portwatch_20261209T14_2.tar"]
st = json.load(open(os.path.join(root, "state", "uploader.json")))
assert st["objects"][clash]["status"] == "clash" and st["objects"][moved]["status"] == "uploaded"
assert st["files"]["portwatch"]["20261209T1218Z.json"]["object"] == moved
assert not os.listdir(os.path.join(root, "outbox", "portwatch", "2026-12-09"))
# an object with no sha256 in its metadata (or another one) is never taken as ours
assert U.clash_name(st, clash) == "portwatch/2026-12-09/portwatch_20261209T14_3.tar"

# disk floor: below 3 GB nothing is packed, DISK_LOW is written and stays until cleared by hand
write(os.path.join(d, "portwatch", "20261209T1815Z.json"), "{4}", 80)
before = set(b.objects)
U.run(root, b, now=NOW, free=lambda _p: 2.5e9)
assert set(b.objects) == before and os.path.exists(os.path.join(root, "state", "DISK_LOW"))
U.run(root, b, now=NOW, free=BIG)
assert set(b.objects) == before, "packed again before DISK_LOW was cleared"
os.remove(os.path.join(root, "state", "DISK_LOW"))
U.run(root, b, now=NOW, free=BIG)
assert len(b.objects) == len(before) + 2

# cleanup: older than 21 days and uploaded -> deleted; older but never uploaded -> kept
old = NOW.timestamp() - 22 * 86400
up_file = os.path.join(d, "portwatch", "20261209T0615Z.json")
os.utime(up_file, (old, old))
st = json.load(open(os.path.join(root, "state", "uploader.json")))
st["files"]["portwatch"]["20261209T0615Z.json"]["mtime"] = old
json.dump(st, open(os.path.join(root, "state", "uploader.json"), "w"))
stray = os.path.join(d, "portwatch", "old", "never.json")
write(stray, "{}", 22 * 1440)
b.fail = True                                    # the stray gets packed but can't go up: still kept
U.run(root, b, now=NOW, free=BIG)
assert not os.path.exists(up_file) and os.path.exists(stray)
print("ok: uploader never reuses a name, checks the sha256 on a 412, respects the disk floor and only deletes uploaded old files")
