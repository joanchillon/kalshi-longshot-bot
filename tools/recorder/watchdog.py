"""kalrec watchdog (every 5 minutes from kalrec-watchdog.timer, user kalrec). Only stdlib, never talks to Kalshi.

For each flow it checks that latido.txt, or last_ok_end_utc in status.json (the last scan that worked, so a recorder
that keeps failing is caught even though it rewrites status.json), or else the newest file, is fresh and that there is no
ALARMA.txt. Fresh means newer than 2 recorder cycles plus a small grace: 2 cycles without data count as a fail.
It also fails on state/DISK_LOW and when the hourly uploader has not run for MAX_UPLOADER_AGE.
Then it pings healthchecks: the base URL when everything is fine, <url>/fail with the reasons otherwise.
The URL comes only from the environment (HC_URL, set by systemd from /etc/kalrec/hc.env, 600 root, written by
Joan with kalrec-set-hc.sh). It is never printed."""
import datetime as dt
import json
import os
import sys
import urllib.request

ROOT = os.environ.get("KALREC_ROOT", "/srv/kalrec")
GRACE_S = 120
# flow folder -> seconds between two writes of the recorder. Fresh = 2 cycles + grace.
FLOWS = {
    "rec_publica": 600,        # rec_publica.py --every 600: rewrites latido.txt every cycle
    "portwatch": 6 * 3600,     # portwatch_rec.py from a timer every 6 h at :15 (its own check uses 13 h)
    # lip_recorder.py scans every 180 s, but the hourly program refresh makes a scan last up to ~520 s (PC, 8 dic):
    # 600 s keeps 2 cycles = 22 min. kbook is written by the same scans (weather books only).
    "lip_recorder": 600,       # status.json last_ok_end_utc
    "kbook": 600,              # newest file under book/<day>/
    "hourly_wx": 60,           # hourly_wx.py every 60 s (PC: longest gap 81 s); status.json; stops at end_utc
}
DEFAULT_CYCLE = 300            # any other flow folder (phase 2 recorders)
MAX_UPLOADER_AGE = 2.5 * 3600  # the uploader runs every hour


def _utc_ts(s):
    t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


def read_status(flow_dir):
    try:
        with open(os.path.join(flow_dir, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else None
    except (OSError, ValueError):
        return None


def latest_mtime(flow_dir):
    lat = os.path.join(flow_dir, "latido.txt")
    if os.path.exists(lat):
        return os.path.getmtime(lat), "latido.txt"
    st = read_status(flow_dir)
    if st is not None:
        try:
            return _utc_ts(st["last_ok_end_utc"]), "last good scan (status.json)"
        except (KeyError, TypeError, ValueError):
            return None, "status.json"
    best = None
    for d, _, files in os.walk(flow_dir):
        for name in files:
            if name == "ALARMA.txt" or name.startswith("."):
                continue
            m = os.path.getmtime(os.path.join(d, name))
            best = m if best is None or m > best else best
    return best, "newest file"


def check(root, now_ts, flows=None):
    """Returns the list of problems (empty = all fine)."""
    flows = FLOWS if flows is None else flows
    data = os.path.join(root, "data")
    names = set(flows)
    if os.path.isdir(data):
        names |= {n for n in os.listdir(data) if os.path.isdir(os.path.join(data, n)) and not n.startswith(".")}
    problems = []
    for flow in sorted(names):
        fdir = os.path.join(data, flow)
        if not os.path.isdir(fdir):
            problems.append(f"{flow}: no data folder")
            continue
        if os.path.exists(os.path.join(fdir, "ALARMA.txt")):
            try:
                with open(os.path.join(fdir, "ALARMA.txt"), encoding="utf-8", errors="replace") as f:
                    first = f.readline().strip()[:120]
            except OSError:
                first = ""
            problems.append(f"{flow}: ALARMA.txt {first}")
        st = read_status(fdir)
        try:
            if st and st.get("end_utc") and now_ts >= _utc_ts(st["end_utc"]):
                continue          # the campaign ended (hourly_wx stops itself at HWX_END): nothing to watch
        except (TypeError, ValueError):
            pass
        limit = 2 * flows.get(flow, DEFAULT_CYCLE) + GRACE_S
        m, what = latest_mtime(fdir)
        if m is None:
            problems.append(f"{flow}: no good scan yet" if what == "status.json" else f"{flow}: no data yet")
        elif now_ts - m > limit:
            problems.append(f"{flow}: {what} {int((now_ts - m) / 60)} min old (limit {int(limit / 60)} min)")
    disk_low = os.path.join(root, "state", "DISK_LOW")
    if os.path.exists(disk_low):
        problems.append("DISK_LOW")
    try:
        with open(os.path.join(root, "state", "uploader.json"), encoding="utf-8") as f:
            st = json.load(f)
        last = dt.datetime.strptime(st["last_run"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
        if now_ts - last > MAX_UPLOADER_AGE:
            problems.append(f"uploader: last run {int((now_ts - last) / 60)} min ago")
        failed = (st.get("last_result") or {}).get("failed")
        if failed:
            problems.append(f"uploader: {failed} uploads failed in the last run")
    except FileNotFoundError:
        problems.append("uploader: never ran")
    except (ValueError, KeyError, OSError) as e:
        problems.append(f"uploader: unreadable state ({type(e).__name__})")
    return problems


def ping(url, problems, opener=urllib.request.urlopen):
    """POST the reasons to /fail, or "ok" to the base URL. Returns the URL kind used."""
    target = url.rstrip("/") + ("/fail" if problems else "")
    body = ("\n".join(problems) or "ok").encode("utf-8")[:10000]
    opener(urllib.request.Request(target, data=body, method="POST"), timeout=15).read()
    return "fail" if problems else "ok"


def main():
    import time
    problems = check(ROOT, time.time())
    for p in problems:
        print("FAIL", p, flush=True)
    url = os.environ.get("HC_URL", "").strip()
    if not url.startswith("https://"):
        print("HC_URL is not set in /etc/kalrec/hc.env (run sudo kalrec-set-hc.sh): no ping sent", flush=True)
        sys.exit(2)
    try:
        kind = ping(url, problems)
    except Exception as e:
        print(f"ping failed: {type(e).__name__}", flush=True)
        sys.exit(3)
    print(f"ping {kind} ({len(problems)} problems)", flush=True)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
