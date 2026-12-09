"""Pulls the kalrec recorder tars from the kalshi-rec bucket to Joan's PC (task KalshiResearch-RecorderPull, hourly).

Run it through pull.ps1, which decrypts the read-only bucket URL (PAR, saved by set_par.ps1 with DPAPI) and
passes it in the KALREC_PAR environment variable of this process only. The URL is never printed or written.

* Lists the bucket, takes every <flow>/<day>/<flow>_<hour>.tar whose .sha256 is also there and that is not in
  the local state file yet, downloads both, checks the sha256 and extracts into
  <dest>/<flow>/<day>/ (default D:\\Research\\kalshi\\data\\raw\\oracle_rec).
* Never overwrites: a file already there with the same content is skipped; a different one is kept and the new
  copy is written as <name>.conflict-<sha8> (and reported).
* Writes <dest>/latido.txt every run and <dest>/ALARMA.txt when nothing new came down for more than 7 days.
Only stdlib. Read only: GET requests to the bucket URL, nothing else."""
import argparse
import datetime as dt
import hashlib
import io
import json
import os
import posixpath
import re
import sys
import tarfile
import time
import urllib.parse
import urllib.request

DEST = r"D:\Research\kalshi\data\raw\oracle_rec"
STALE_DAYS = 7
NAME_RE = re.compile(r"^([A-Za-z0-9_.-]+)/(\d{4}-\d{2}-\d{2})/[A-Za-z0-9_.-]+\.tar$")


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def http_get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "kalrec-pull"}), timeout=120) as r:
                return r.read()
        except Exception as e:   # never show the URL: it is the secret
            err = type(e).__name__ + (f" {e.code}" if hasattr(e, "code") else "")
            time.sleep(3 * (i + 1))
    raise RuntimeError("bucket request failed: " + err)


def list_objects(par, get=http_get):
    names, start = [], None
    while True:
        q = {"fields": "name,size"}
        if start:
            q["start"] = start
        d = json.loads(get(par + "?" + urllib.parse.urlencode(q)))
        names += [o["name"] for o in d.get("objects", [])]
        start = d.get("nextStartWith")
        if not start:
            return names


def safe_members(tar):
    for m in tar.getmembers():
        n = m.name
        if not m.isfile() or n.startswith("/") or ":" in n or ".." in n.split("/") or "\\" in n:
            raise ValueError(f"unsafe member in tar: {n!r}")
        yield m


def extract(tar_bytes, target_dir):
    """Writes every member under target_dir without overwriting. Returns (written, same, conflicts)."""
    written = same = 0
    conflicts = []
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
        for m in safe_members(tar):
            data = tar.extractfile(m).read()
            out = os.path.join(target_dir, *posixpath.normpath(m.name).split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            if os.path.exists(out):
                with open(out, "rb") as f:
                    if f.read() == data:
                        same += 1
                        continue
                out = f"{out}.conflict-{hashlib.sha256(data).hexdigest()[:8]}"
                conflicts.append(os.path.relpath(out, target_dir))
                if os.path.exists(out):
                    continue
            with open(out + ".part", "wb") as f:
                f.write(data)
            os.replace(out + ".part", out)
            written += 1
    return written, same, conflicts


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"done": {}, "last_new": None}


def save_state(path, s):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def pull(par, dest, get=http_get, now=None):
    now = now or utcnow()
    if not par.endswith("/"):
        par += "/"
    os.makedirs(dest, exist_ok=True)
    spath = os.path.join(dest, "_pull_state.json")
    state = load_state(spath)
    names = list_objects(par, get)
    have = set(names)
    new = problems = 0
    for name in sorted(names):
        m = NAME_RE.match(name)
        if not m or name in state["done"] or name + ".sha256" not in have:
            continue
        flow, day = m.group(1), m.group(2)
        data = get(par + urllib.parse.quote(name, safe="/"))
        want = get(par + urllib.parse.quote(name + ".sha256", safe="/")).decode("ascii").split()[0]
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            print(f"SHA_MISMATCH {name}: will try again next run", flush=True)
            problems += 1
            continue
        w, s, c = extract(data, os.path.join(dest, flow, day))
        for x in c:
            print(f"CONFLICT {flow}/{day}/{x} (different content, both kept)", flush=True)
        state["done"][name] = {"sha256": got, "written": w, "same": s, "conflicts": len(c),
                               "t": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        state["last_new"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        save_state(spath, state)
        new += 1
        print(f"ok {name}: {w} new files, {s} already there, {len(c)} conflicts", flush=True)
    if state.get("first_run") is None:
        state["first_run"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    save_state(spath, state)
    ref = state.get("last_new") or state["first_run"]
    age_d = (now - dt.datetime.strptime(ref, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)).total_seconds() / 86400
    with open(os.path.join(dest, "latido.txt"), "w", encoding="utf-8") as f:
        f.write(f"{now:%Y-%m-%dT%H:%M:%SZ} new={new} problems={problems} days_since_new={age_d:.1f}\n")
    alarm = os.path.join(dest, "ALARMA.txt")
    if age_d > STALE_DAYS:
        with open(alarm, "w", encoding="utf-8") as f:
            f.write(f"{now:%Y-%m-%dT%H:%M:%SZ} nothing new from kalrec for {age_d:.1f} days (> {STALE_DAYS})\n")
        print(f"ALARMA: nothing new for {age_d:.1f} days", flush=True)
        return 2
    if os.path.exists(alarm):
        os.replace(alarm, os.path.join(dest, f"ALARMA_resuelta_{now:%Y%m%dT%H%MZ}.txt"))
    return 1 if problems else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=DEST)
    a = ap.parse_args()
    par = os.environ.get("KALREC_PAR", "").strip()
    if not par.startswith("https://"):
        print("KALREC_PAR is not set: run this through pull.ps1 (and set_par.ps1 once)", flush=True)
        sys.exit(4)
    sys.exit(pull(par, a.dest))


if __name__ == "__main__":
    main()
