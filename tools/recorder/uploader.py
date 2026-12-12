"""kalrec uploader (runs every hour from kalrec-uploader.timer, user kalrec, no keys).

For each flow folder /srv/kalrec/data/<flow>/ it packs the files that have stopped changing (quiet for
KALREC_QUIET_MIN minutes) into one gzip tar per flow and hour (<flow>/<day>/<flow>_<hour>.tar.gz), writes its
.sha256 and uploads both to the private bucket (default kalshi-rec) with if-none-match: *, signed by the VM's
instance principal. Once a UTC day is closed for a flow it also uploads <flow>/<day>/MANIFEST_<day>.json (every file
of that day with its sha256, size, tar and the recorder version), the same way.

Rules:
* Never overwrites and never deletes anything in the bucket (there is no delete call in this file, and the
  bucket policy only grants OBJECT_CREATE and OBJECT_INSPECT). Object names are never reused: a name already in
  the state file gets a _2, _3 suffix (so does a name the bucket already holds with other content:
  NAME_CLASH), and a file that changes after it was uploaded goes up again as <name>.rev<n>, so the copy already uploaded is never replaced.
* What was packed and uploaded is kept in the state file (state/uploader.json, written atomically).
* Local files older than KALREC_KEEP_DAYS (21) are deleted, only once they were uploaded.
* With less than KALREC_MIN_FREE_GB (3) free it packs nothing, writes state/DISK_LOW and logs DISK_LOW.
  kalrec-diskguard.path then stops the recorders. Clearing it is by hand (see deploy/kalrec/README.md).
Only stdlib plus the oci SDK (imported only when uploading for real). Never talks to Kalshi."""
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import tarfile
import time

ROOT = os.environ.get("KALREC_ROOT", "/srv/kalrec")
BUCKET = os.environ.get("KALREC_BUCKET", "kalshi-rec")
QUIET_MIN = float(os.environ.get("KALREC_QUIET_MIN", "70"))
KEEP_DAYS = float(os.environ.get("KALREC_KEEP_DAYS", "21"))
# folder of the third party recorders, next to this file (/srv/kalrec/app/external) and the deployed repo SHA
APP = os.path.dirname(os.path.abspath(__file__))
# flow -> the recorder script that writes it (its sha256 goes into the daily MANIFEST as the recorder version)
FLOW_SCRIPT = {"rec_publica": "rec_publica.py", "portwatch": "portwatch_rec.py", "lip_recorder": "lip_recorder.py",
               "kbook": "lip_recorder.py", "hourly_wx": "hourly_wx.py"}
MIN_FREE_GB = float(os.environ.get("KALREC_MIN_FREE_GB", "3"))
# files that are rewritten in place by the recorders, or are not data: never packed (the watchdog reads some).
# status.json and state.json are rewritten every scan, recorder.lock is the single instance lock and recorder.log*
# rotates (renamed). Append-only files ARE packed: scans/scans_<day>.csv goes quiet once its UTC day closes (one
# upload), gaps.csv only grows at a restart or after failed scans (a few small .rev<n> a week at most).
SKIP = {"latido.txt", "ALARMA.txt", "status.json", "state.json", "recorder.lock"}
SKIP_PREFIX = ("recorder.log",)
TAR_EXT = ".tar.gz"


def log(msg):
    print(f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ} {msg}", flush=True)


def paths(root):
    return {"data": os.path.join(root, "data"), "outbox": os.path.join(root, "outbox"),
            "state": os.path.join(root, "state", "uploader.json"),
            "disk_low": os.path.join(root, "state", "DISK_LOW")}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
    except FileNotFoundError:
        s = {}
    s.setdefault("files", {})
    s.setdefault("objects", {})
    return s


def save_state(path, s):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def free_bytes(path):
    return shutil.disk_usage(path).free


def flow_files(flow_dir):
    """(relpath, fullpath) of every data file of one flow, in a stable order."""
    out = []
    for d, dirs, files in os.walk(flow_dir):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for name in sorted(files):
            if name in SKIP or name.startswith((".",) + SKIP_PREFIX) or name.endswith(".tmp"):
                continue
            full = os.path.join(d, name)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            out.append((os.path.relpath(full, flow_dir).replace(os.sep, "/"), full))
    return out


def object_name(state, flow, now):
    base = f"{flow}/{now:%Y-%m-%d}/{flow}_{now:%Y%m%dT%H}"
    name, n = base + TAR_EXT, 1
    while name in state["objects"]:
        n += 1
        name = f"{base}_{n}{TAR_EXT}"
    return name


def split_ext(name):
    for ext in (".tar.gz", ".tar", ".json"):
        if name.endswith(ext):
            return name[:-len(ext)], ext
    return name, ""


def pack(root, state, now, quiet_min=QUIET_MIN):
    """Packs new or changed quiet files into one tar per flow. Returns the new object names (pending)."""
    p = paths(root)
    created = []
    if not os.path.isdir(p["data"]):
        return created
    cutoff = now.timestamp() - quiet_min * 60
    for flow in sorted(os.listdir(p["data"])):
        fdir = os.path.join(p["data"], flow)
        if flow.startswith(".") or not os.path.isdir(fdir):
            continue
        seen = state["files"].setdefault(flow, {})
        batch = []   # (member name, fullpath, record)
        for rel, full in flow_files(fdir):
            st = os.stat(full)
            if st.st_mtime > cutoff:
                continue   # still being written
            rec = seen.get(rel)
            if rec and rec["size"] == st.st_size and rec["mtime"] == st.st_mtime:
                continue
            digest = sha256_file(full)
            if rec and rec["sha256"] == digest:
                rec.update(size=st.st_size, mtime=st.st_mtime)
                continue
            rev = (rec["rev"] + 1) if rec else 0
            member = rel if rev == 0 else f"{rel}.rev{rev}"
            batch.append((member, full, {"sha256": digest, "size": st.st_size, "mtime": st.st_mtime, "rev": rev,
                                         "day": day_of(st.st_mtime)}, rel))
        if not batch:
            continue
        name = object_name(state, flow, now)
        local = os.path.join(p["outbox"], *name.split("/"))
        os.makedirs(os.path.dirname(local), exist_ok=True)
        tmp = local + ".tmp"
        with tarfile.open(tmp, "w:gz", format=tarfile.PAX_FORMAT) as tar:
            for member, full, _, _ in batch:
                tar.add(full, arcname=member, recursive=False)
        os.replace(tmp, local)
        digest = sha256_file(local)
        with open(local + ".sha256", "w", encoding="utf-8", newline="\n") as f:
            f.write(f"{digest}  {os.path.basename(local)}\n")
        for member, _, rec, rel in batch:
            rec["object"] = name
            rec["member"] = member
            seen[rel] = rec
        state["objects"][name] = {"status": "pending", "sha256": digest, "files": len(batch),
                                  "packed": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        created.append(name)
        log(f"packed {name} ({len(batch)} files)")
    return created


def day_of(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d")


def recorder_version(root, flow):
    """What wrote this flow: script name, its sha256, the version it reports in status.json, the deployed SHA."""
    v = {"script": FLOW_SCRIPT.get(flow)}
    if v["script"] and os.path.exists(os.path.join(APP, "external", v["script"])):
        v["script_sha256"] = sha256_file(os.path.join(APP, "external", v["script"]))
    try:
        with open(os.path.join(root, "data", flow, "status.json"), encoding="utf-8") as f:
            v["reported"] = json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        pass
    try:
        with open(os.path.join(APP, "VERSION"), encoding="utf-8") as f:
            v["kalrec"] = f.read().strip()
    except OSError:
        pass
    return v


def manifests(root, state, now, quiet_min=QUIET_MIN):
    """Writes <flow>/<day>/MANIFEST_<day>.json (pending, uploaded like a tar with its .sha256) once a UTC day is
    closed for a flow: the day ended more than quiet_min + 10 minutes ago, every data file of that day (by its
    mtime) was packed and each tar holding one is uploaded. Lists every file of the day with the tar member,
    sha256, size and object, plus the recorder version. One per day and flow, never rewritten (state["manifests"])."""
    p = paths(root)
    made = []
    today = now.strftime("%Y-%m-%d")
    closed_before = (now - dt.timedelta(minutes=quiet_min + 10)).strftime("%Y-%m-%d")
    done = state.setdefault("manifests", {})
    for flow, seen in sorted(state["files"].items()):
        rday = {rel: r.get("day") or day_of(r["mtime"]) for rel, r in seen.items()}   # phase 1 records: no "day"
        days = set(rday.values())
        fdir = os.path.join(p["data"], flow)
        on_disk = {}
        for rel, full in (flow_files(fdir) if os.path.isdir(fdir) else []):
            on_disk.setdefault(day_of(os.stat(full).st_mtime), []).append(rel)
        for day in sorted(days):
            if day >= today or day >= closed_before or day in done.setdefault(flow, []):
                continue
            recs = {rel: r for rel, r in seen.items() if rday[rel] == day}
            if any(rel not in recs for rel in on_disk.get(day, [])):
                continue        # a file of that day is not packed yet (or changed): wait
            if any(state["objects"].get(r.get("object"), {}).get("status") != "uploaded" for r in recs.values()):
                continue
            body = {"flow": flow, "day": day, "made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "recorder": recorder_version(root, flow),
                    "files": [{"path": rel, "member": r["member"], "sha256": r["sha256"], "size": r["size"],
                               "rev": r["rev"], "object": r["object"]} for rel, r in sorted(recs.items())]}
            base = f"{flow}/{day}/MANIFEST_{day}.json"
            name = base if base not in state["objects"] else clash_name(state, base)
            local = os.path.join(p["outbox"], *name.split("/"))
            os.makedirs(os.path.dirname(local), exist_ok=True)
            with open(local + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                json.dump(body, f, indent=1, sort_keys=True)
            os.replace(local + ".tmp", local)
            digest = sha256_file(local)
            with open(local + ".sha256", "w", encoding="utf-8", newline="\n") as f:
                f.write(f"{digest}  {os.path.basename(local)}\n")
            state["objects"][name] = {"status": "pending", "sha256": digest, "files": len(recs),
                                      "packed": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "manifest": day}
            done[flow].append(day)
            made.append(name)
            log(f"manifest {name} ({len(recs)} files)")
    old = (now - dt.timedelta(days=KEEP_DAYS + 30)).strftime("%Y-%m-%d")
    for flow in done:
        done[flow] = [d for d in done[flow] if d >= old]     # their files left the state long ago
    return made


def clash_name(state, name):
    """A free name for an object whose name is already taken in the bucket by other content: <stem>_<n><ext>."""
    (stem, ext), n = split_ext(name), 2
    while f"{stem}_{n}{ext}" in state["objects"]:
        n += 1
    return f"{stem}_{n}{ext}"


def rename_pending(root, state, name, state_path):
    """Moves a pending tar (local files, state, file records) to a new free name. The old name stays in the
    state as "clash" so it is never used again. Returns the new name."""
    p = paths(root)
    new = clash_name(state, name)
    old_local = os.path.join(p["outbox"], *name.split("/"))
    new_local = os.path.join(p["outbox"], *new.split("/"))
    os.makedirs(os.path.dirname(new_local), exist_ok=True)
    os.replace(old_local, new_local)
    with open(new_local + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{state['objects'][name]['sha256']}  {os.path.basename(new_local)}\n")
    if os.path.exists(old_local + ".sha256"):
        os.remove(old_local + ".sha256")
    state["objects"][new] = state["objects"][name]
    state["objects"][name] = {"status": "clash", "renamed_to": new}
    for seen in state["files"].values():
        for rec in seen.values():
            if rec.get("object") == name:
                rec["object"] = new
    save_state(state_path, state)
    return new


def upload_pending(root, state, store, state_path):
    """Uploads every pending tar and then its .sha256, each with its sha256 in the object metadata.
    'exists' (412) only counts as done when the object in the bucket has the same sha256 (an earlier run
    put it but the state was not saved). Other content under that name: NAME_CLASH, the tar gets a new name
    and goes up under it; the object already in the bucket is never touched."""
    p = paths(root)
    done = failed = 0
    for name in sorted(k for k, o in state["objects"].items() if o["status"] == "pending"):
        obj = state["objects"][name]
        try:
            for _ in range(5):                     # a few clashes in a row would be very odd: then retry next hour
                local = os.path.join(p["outbox"], *name.split("/"))
                clash = False
                for oname, path in ((name, local), (name + ".sha256", local + ".sha256")):
                    digest = sha256_file(path)
                    if store.put(oname, path, digest) == "created":
                        continue
                    theirs = store.head_sha256(oname)
                    if theirs == digest:
                        log(f"{oname} already in the bucket (412) with the same sha256: kept as it is")
                        continue
                    clash = True
                    break
                if not clash:
                    break
                new = rename_pending(root, state, name, state_path)
                log(f"NAME_CLASH {oname} is in the bucket with other content (sha256 {theirs or 'unknown'}): "
                    f"left as it is, ours goes up as {new}")
                name = new
            else:
                raise RuntimeError("NAME_CLASH 5 times in a row")
            obj["status"] = "uploaded"
            obj["uploaded"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            save_state(state_path, state)
            for f in (local, local + ".sha256"):
                if os.path.exists(f):
                    os.remove(f)
            done += 1
        except Exception as e:   # keep it pending, next hour tries again
            failed += 1
            log(f"UPLOAD_FAIL {name}: {str(e)[:200]}")
    return done, failed


def cleanup(root, state, now, keep_days=KEEP_DAYS):
    """Deletes local data files older than keep_days, only if exactly that file was uploaded."""
    p = paths(root)
    cutoff = now.timestamp() - keep_days * 86400
    removed = kept = 0
    for flow, seen in state["files"].items():
        fdir = os.path.join(p["data"], flow)
        if not os.path.isdir(fdir):
            continue
        for rel, full in flow_files(fdir):
            st = os.stat(full)
            if st.st_mtime > cutoff:
                continue
            rec = seen.get(rel)
            obj = state["objects"].get(rec.get("object", "")) if rec else None
            if rec and obj and obj["status"] == "uploaded" and rec["size"] == st.st_size and rec["mtime"] == st.st_mtime:
                os.remove(full)
                del seen[rel]          # the state file would otherwise grow by every file ever recorded
                removed += 1
            else:
                kept += 1
        for d, dirs, files in os.walk(fdir, topdown=False):
            if d != fdir and not os.listdir(d):
                os.rmdir(d)
    if kept:
        log(f"OLD_NOT_UPLOADED {kept} local files older than {keep_days:g} days were not uploaded: kept")
    return removed


def disk_ok(root, min_free_gb=MIN_FREE_GB, free=free_bytes):
    p = paths(root)
    left = free(root)
    if left >= min_free_gb * 1e9 and not os.path.exists(p["disk_low"]):
        return True
    if not os.path.exists(p["disk_low"]):
        os.makedirs(os.path.dirname(p["disk_low"]), exist_ok=True)
        with open(p["disk_low"], "w", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ} free={left / 1e9:.2f} GB "
                    f"< {min_free_gb:g} GB\n")
    log(f"DISK_LOW free={left / 1e9:.2f} GB (min {min_free_gb:g} GB): nothing packed until state/DISK_LOW is cleared")
    return False


def run(root, store, now=None, free=free_bytes):
    now = now or dt.datetime.now(dt.timezone.utc)
    p = paths(root)
    state = load_state(p["state"])
    ok = disk_ok(root, free=free)
    if ok:
        pack(root, state, now)
        save_state(p["state"], state)
    done, failed = upload_pending(root, state, store, p["state"])
    # after the upload, so a day's MANIFEST goes up in the same run as the day's last tar
    if ok and manifests(root, state, now):
        save_state(p["state"], state)
        d2, f2 = upload_pending(root, state, store, p["state"])
        done, failed = done + d2, failed + f2
    removed = cleanup(root, state, now)
    state["last_run"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    state["last_result"] = {"uploaded": done, "failed": failed, "removed_local": removed}
    save_state(p["state"], state)
    log(f"done: uploaded={done} failed={failed} removed_local={removed}")
    return 1 if failed else 0


class OciStore:
    """Object Storage with the VM's instance principal. Only put_object (always with if-none-match: *) and
    head_object."""

    def __init__(self, bucket=BUCKET, namespace=None):
        import oci   # only on the VM
        self.oci = oci
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        self.client = oci.object_storage.ObjectStorageClient(config={}, signer=signer)
        self.ns = namespace or os.environ.get("OCI_NAMESPACE") or self.client.get_namespace().data
        self.bucket = bucket

    def put(self, name, path, sha256):
        """Creates the object with its sha256 in the metadata and Content-MD5 (the server refuses a corrupt
        body). Returns "created", or "exists" on 412 (the name is taken; the caller compares the sha256)."""
        import base64
        h = hashlib.md5()
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        md5 = base64.b64encode(h.digest()).decode()
        with open(path, "rb") as body:
            try:
                self.client.put_object(self.ns, self.bucket, name, body, if_none_match="*", content_md5=md5,
                                       opc_meta={"sha256": sha256}, content_type="application/octet-stream")
                return "created"
            except self.oci.exceptions.ServiceError as e:
                if e.status == 412:
                    return "exists"
                raise

    def head_sha256(self, name):
        """sha256 kept in the metadata of an object already in the bucket (OBJECT_INSPECT), or None."""
        r = self.client.head_object(self.ns, self.bucket, name)
        return {k.lower(): v for k, v in r.headers.items()}.get("opc-meta-sha256")


def main():
    sys.exit(run(ROOT, OciStore()))


if __name__ == "__main__":
    main()
