"""
The engine's home on Render (free, Oregon). Runs on its own:

  * full market scan and new orders every SCAN_MINUTES (3)
  * order guard every GUARD_MINUTES (1): pull resting orders where YES is climbing

Render's free disk is wiped on restarts, so the permanent record lives in the
GitHub repo. Every 30 minutes GitHub calls POST /sync: it sends the saved state
(used only after a restart), the DRY_RUN setting and the list of losing series,
and receives every log line, balance reading and settled pick since the last
sync, which it commits to data/.

After a restart the engine waits for the first sync before trading, so it always
knows the DRY_RUN setting and the saved state.

Keeps itself awake by calling its own address every 5 minutes (keepalive).
POST /sync needs RUN_TOKEN, so nobody else can change anything.
"""

import sys
import csv
import hmac
import json
import os
import tempfile
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import engine as kb
import livewatch

RUN_TOKEN = os.environ.get("RUN_TOKEN", "")
SCAN_MINUTES = int(os.environ.get("SCAN_MINUTES", "3"))
STOP_LOSS_MINUTES = int(os.environ.get("STOP_LOSS_MINUTES", "5"))
GUARD_MINUTES = int(os.environ.get("GUARD_MINUTES", "1"))
# B1 (plan parada_sin_github): the engine's own heartbeat. After every finished scan (paused ones
# too) it pings this private healthchecks.io URL, and URL/fail when the scan raised, so Joan hears of
# a dead VM or a hung engine in ~10 min instead of ~75. From /etc/kapp/heartbeat-engine.env (drop-in);
# no URL, no ping. The URL is a secret: never logged.
HC_ENGINE_URL = os.environ.get("HC_ENGINE_URL", "").strip()
HC_TIMEOUT_S = 5
# A1 (plan parada_sin_github, Joan Dec 9 2026: N = 70): with no sync for this many minutes, stops sent
# through the repo (PAUSED.flag, lease owner none) and the sync's rules (tails brake, K-R1) can't reach
# the engine, so it stops opening entries by itself until a sync arrives again. 0 turns it off.
SYNC_STALE_MIN = int(os.environ.get("SYNC_STALE_MIN", "70"))

LOCK = threading.Lock()
STATUS = {"synced": False, "pause_reported": False, "location_reported": False, "last_scan": 0.0,
          "last_stop_loss": 0.0, "last_guard": 0.0, "last_error": None, "started": time.time()}

# Where the engine keeps its rows between syncs. Default: a fresh temp folder (Render's disk is wiped
# anyway), so a restart loses every row since the last sync. ENGINE_PERSIST=1 (Oracle) keeps them in
# ENGINE_DATA_DIR instead, which must be an absolute path outside the repo's own data/ folder (the
# sync deletes the engine's files after handing them over).
PERSIST = os.environ.get("ENGINE_PERSIST", "").strip().lower() in ("1", "true", "yes")
REPO_DATA = os.path.join(kb.HERE, "data")


def work_dir():
    if not PERSIST:
        return tempfile.mkdtemp()
    d = __import__("endpoints").env("ENGINE_DATA_DIR", "DATA_DIR", "")
    if not data_dir_ok(d):
        print(f"refusing to start: ENGINE_PERSIST needs ENGINE_DATA_DIR as an absolute path outside "
              f"the repo checkout {kb.HERE} (got {d!r})", file=sys.stderr)
        raise SystemExit(2)
    os.makedirs(d, exist_ok=True)
    return d


def data_dir_ok(d):
    """Absolute, and not the repo checkout, its data/ folder or anything below them (symlinks
    followed): the sync commits data/ and deletes the engine's files after handing them over."""
    if not d or not os.path.isabs(d):
        return False
    real = os.path.realpath(d)
    for root in (os.path.realpath(kb.HERE), os.path.realpath(REPO_DATA)):
        if os.path.commonpath([real, root]) == root:
            return False
    return True


TMP = work_dir()
kb.DATA_DIR = TMP
kb.LOG_FILE = os.path.join(TMP, "engine_log.csv")
kb.EQUITY_FILE = os.path.join(TMP, "equity.csv")
kb.STATE_FILE = os.path.join(TMP, "state.json")
kb.CACHE_FILE = os.path.join(TMP, "cache.json")     # caches stay on the server, never synced (K18)
kb.PAUSE_FLAG = os.path.join(TMP, "PAUSED.flag")
kb.LOCATION_FLAG = os.path.join(TMP, "LOCATION_BLOCKED.flag")
kb.SETTLE_FILE = os.path.join(TMP, "settlements.csv")
kb.FILL_FILE = os.path.join(TMP, "fill_quality.csv")
kb.FEATURE_FILE = os.path.join(TMP, "pick_features.csv")
kb.PICK_FILE = os.path.join(TMP, "picks.csv")
kb.ALL_FILL_FILE = os.path.join(TMP, "fills.csv")
kb.CERTAIN_FILE = os.path.join(TMP, "certain_no.csv")
kb.SHADOW_LF_FILE = os.path.join(TMP, "shadow_late_favorites.csv")
kb.SCANLOG_FILE = os.path.join(TMP, "scan_log.csv")
kb.ORDERS_FILE = os.path.join(TMP, "order_outcomes.csv")
kb.METAR_FILE = os.path.join(TMP, "metar.csv")
kb.CLV_FILE = os.path.join(TMP, "clv.csv")
kb.PRED_FILE = os.path.join(TMP, "predictions.csv")
kb.BOOK_FILE = os.path.join(TMP, "order_books.csv")
kb.QUEUE_FILE = os.path.join(TMP, "queue_positions.csv")
kb.ARMS_FILE = os.path.join(TMP, "order_arms.csv")
kb.CERTAIN_V2_FILE = os.path.join(TMP, "certain_no_v2.csv")
kb.PICKS_V2_FILE = os.path.join(TMP, "picks_v2.csv")
kb.BOOK_FLAGS_FILE = os.path.join(TMP, "book_flags.csv")
SCAN_FILE = os.path.join(TMP, "last_scan.json")
PENDING_FILE = os.path.join(TMP, "pending_batch.json")   # used only with ENGINE_PERSIST
SYNC_SEEN_FILE = os.path.join(TMP, "sync_seen.json")     # A1: time of the last sync, kept across restarts
FLAGS_FILE = os.path.join(TMP, "flag_sync.json")         # used only with ENGINE_PERSIST

kb.load_config()
kb.load_env()
RENDER_DRY_RUN = kb.DRY_RUN            # DRY_RUN set in Render's Environment (default true)
kb.DRY_RUN = True                      # until a sync or the self start says otherwise
SELF_START_MINUTES = 3                 # trade without GitHub if no sync arrives by then
KEEPALIVE_MINUTES = 5                  # free Render sleeps after 15 idle minutes: ping ourselves
CLIENT = None


def startup_check():
    """Same rule as engine.check_live_config, on this machine's own DRY_RUN (RENDER_DRY_RUN):
    live without a valid ENGINE_HOST_ID refuses to start."""
    if not RENDER_DRY_RUN and not kb.host_valid():
        print(f"refusing to start live: ENGINE_HOST_ID {kb.HOST_ID!r} missing or invalid", file=sys.stderr)
        raise SystemExit(2)


def state_digest(state):
    """Same digest on any machine for the same state (used to check the move to Oracle)."""
    import hashlib
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshot(state):
    """What the account and engine look like at this sync: open positions and resting orders from
    the exchange, plus a digest of the state handed over. Never fails the sync."""
    out = {"host": os.environ.get("ENGINE_HOST_ID", ""), "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "state_sha256": state_digest(state), "engine_tickers": len(state.get("engine_tickers") or {}),
           "engine_ticker_names": sorted(state.get("engine_tickers") or []),
           "lease_held": kb.lease_ok(force=True), "dry_run": kb.DRY_RUN,
           "peak_equity_c": state.get("peak_equity_c")}
    try:
        k = client()
        out["positions"] = sorted([p["ticker"], p.get("position_fp") or p.get("position")]
                                  for p in k.paged("/portfolio/positions", "market_positions", {"limit": 200})
                                  if float(p.get("position_fp") or p.get("position") or 0) != 0)
        out["resting_orders"] = sorted(o.get("order_id", "") for o in
                                       k.paged("/portfolio/orders", "orders", {"status": "resting", "limit": 200}))
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def client():
    global CLIENT
    if CLIENT is None:
        CLIENT = kb.Kapp(kb.API_KEY_ID, os.path.join(kb.HERE, kb.PRIVATE_KEY_FILE))
    return CLIENT


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ""


PENDING = {}                       # last batch handed to GitHub, kept until GitHub confirms it saved it


def save_pending():
    """With ENGINE_PERSIST the unconfirmed batch also survives a restart (written atomically)."""
    if not PERSIST:
        return
    tmp = PENDING_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(PENDING, f)
    os.replace(tmp, PENDING_FILE)


def _rows_ok(x, kind):
    return isinstance(x, list) and all(isinstance(r, kind) for r in x)


def pending_ok(data):
    """A saved batch is used only if every part has the shape sync() wrote. Anything else is
    ignored: those rows were already handed over once, and nothing is invented."""
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
        return False
    if not _rows_ok(data.get("log_rows"), str) or not _rows_ok(data.get("equity_rows"), str):
        return False
    extra = data.get("extra")
    return isinstance(extra, dict) and all(isinstance(k, str) and _rows_ok(v, dict) for k, v in extra.items())


def load_pending():
    if not PERSIST:
        return
    try:
        with open(PENDING_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    if pending_ok(data):
        PENDING.update(id=data["id"], log_rows=data["log_rows"], equity_rows=data["equity_rows"],
                      extra=data["extra"])
    else:
        print("pending_batch.json ignored: not a batch this server wrote", file=sys.stderr)


load_pending()


# ---------------------------------------------------------------- flags (ENGINE_PERSIST)
# With a persistent folder, PAUSED.flag and LOCATION_BLOCKED.flag outlive a restart, so the engine
# must know which of its flags the repo already has. A flag counts as confirmed only once the repo
# acknowledged a batch that carried it (or the repo itself has it). Then:
#   * repo has the flag            -> keep or create it here;
#   * repo lacks it, ours confirmed and untouched since we sent it -> a person deleted it: clear now;
#   * repo lacks it, ours not confirmed yet -> new here, not synced yet: keep it and report it.
FLAG_NAMES = {"pause": "PAUSED.flag", "location": "LOCATION_BLOCKED.flag"}


def _flag_path(key):
    return kb.PAUSE_FLAG if key == "pause" else kb.LOCATION_FLAG


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _flag_record(rec):
    """One flag's record, or the safe default (not confirmed: never clears a flag) if any field is
    missing or has the wrong type."""
    default = {"sent_in": None, "sent_mtime": None, "confirmed": False}
    if not isinstance(rec, dict):
        return default
    sent_in, mtime, conf = rec.get("sent_in"), rec.get("sent_mtime"), rec.get("confirmed")
    if not (sent_in is None or (isinstance(sent_in, str) and sent_in)) \
            or not (mtime is None or (isinstance(mtime, int) and not isinstance(mtime, bool))) \
            or not isinstance(conf, bool):
        return default
    return {"sent_in": sent_in, "sent_mtime": mtime, "confirmed": conf}


def load_flags():
    try:
        with open(FLAGS_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {k: _flag_record(data.get(k)) for k in FLAG_NAMES}


def save_flags(flags):
    tmp = FLAGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(flags, f)
    os.replace(tmp, FLAGS_FILE)


def reconcile_flag(flags, key, remote_has, ack, new_id=None, text="flag"):
    """Apply the rules above to one flag. new_id: the batch about to carry the flag (None at a
    restart, when nothing is sent). Returns (flag set now, cleared by the repo)."""
    rec, path = flags[key], _flag_path(key)
    if rec["sent_in"] and ack and ack == rec["sent_in"]:
        rec["confirmed"] = True
    cleared = False
    if remote_has:
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write(text)
            rec["sent_mtime"] = _mtime(path)
        rec["confirmed"] = True
    elif os.path.exists(path) and rec["confirmed"] and _mtime(path) == rec["sent_mtime"]:
        os.remove(path)
        cleared = True
    if os.path.exists(path):
        if new_id:
            if rec["sent_mtime"] != _mtime(path):     # rewritten since: a new flag, confirm again
                rec["confirmed"] = remote_has
            rec["sent_in"], rec["sent_mtime"] = new_id, _mtime(path)
    else:
        rec.update(sent_in=None, sent_mtime=None, confirmed=False)
    return os.path.exists(path), cleared


REPO = os.environ.get("RENDER_GIT_REPO_SLUG") or __import__("endpoints").REPO


def restore_from_github():
    """Right after a restart, before trading on our own: pull the last saved state and the
    pause flag straight from the repo, so a restart never forgets the peak, the add-ons
    done, or a pause. With ENGINE_PERSIST (Oracle) it reads the synced repo checkout on this machine,
    which keeps working when the repo is private. Otherwise it reads the public repo; if it can't,
    the first sync merges."""
    if PERSIST:
        return restore_from_local()
    import requests
    base = f"https://raw.githubusercontent.com/{REPO}/main/data/"
    try:
        r = requests.get(base + "PAUSED.flag", timeout=15)
        if r.status_code == 200:
            open(kb.PAUSE_FLAG, "w").write("paused (restored from GitHub)")
    except Exception:
        pass
    try:
        r = requests.get(base + "LOCATION_BLOCKED.flag", timeout=15)
        if r.status_code == 200:
            open(kb.LOCATION_FLAG, "w").write("location block (restored from GitHub)")
    except Exception:
        pass
    try:
        r = requests.get(base + "state.json", timeout=20)
        if r.status_code == 200:
            with LOCK:
                kb.save_state(merge_state(r.json(), restart_local_state()))
            return True
    except Exception:
        pass
    return False


def restore_from_local():
    """Same as restore_from_github, from this machine's repo checkout (pulled every sync). Flags
    are reconciled against that copy, which is the last state the repo acknowledged."""
    try:
        ack = open(os.path.join(REPO_DATA, "sync_ack.txt")).read().strip()
    except OSError:
        ack = ""
    with LOCK:
        flags = load_flags()
        for key, name in FLAG_NAMES.items():
            _, cleared = reconcile_flag(flags, key, os.path.exists(os.path.join(REPO_DATA, name)), ack,
                                        text=f"{name} (restored from the repo copy)")
            if cleared:
                kb.log(["note", "", "", "", "", "", f"{name} cleared at restart: deleted in the repo"])
        save_flags(flags)
    try:
        with open(os.path.join(REPO_DATA, "state.json")) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict):
        return False
    with LOCK:
        kb.save_state(merge_state(saved, restart_local_state()))
    return True


def restart_local_state():
    """This machine's state at a restart (call under LOCK). An unreadable state.json is moved
    aside, kept for a look, and the repo's saved copy takes over: the coordinated restart is how
    the engine resumes after the fail closed stop (R4). Outside a restart it is never touched."""
    try:
        return kb.load_state()
    except kb.StateUnreadable:
        bad = f"{kb.STATE_FILE}.unreadable-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        os.replace(kb.STATE_FILE, bad)
        kb.log(["note", "", "", "", "", "",
                f"unreadable state.json moved to {os.path.basename(bad)} at restart; "
                "the repo's saved state takes over"])
        return {"peak_equity_c": 0}        # the same empty state load_state gives with no file


# ---------------------------------------------------------------- the loop
def loop():
    while True:
        try:
            if (not STATUS["synced"]
                    and time.time() - STATUS["started"] > SELF_START_MINUTES * 60):
                # GitHub's scheduler is unreliable: don't sit idle waiting for it. But never trade
                # live on an empty state (peak, add-ons, our tickers): wait until the restore works.
                STATUS["github_state"] = restore_from_github()
                if STATUS["github_state"]:
                    with LOCK:
                        kb.DRY_RUN = RENDER_DRY_RUN
                        kb.log(["self_start", "", "", "", "", "",
                                f"no sync in {SELF_START_MINUTES} min, starting with Render's "
                                f"DRY_RUN={'true' if RENDER_DRY_RUN else 'false'}"])
                    STATUS["synced"] = True
                    STATUS["self_started"] = True
                elif not STATUS.get("restore_failed_logged"):
                    STATUS["restore_failed_logged"] = True
                    with LOCK:
                        kb.log(["note", "", "", "", "", "",
                                "saved state not reachable on GitHub: waiting for it or a sync before trading"])
        except Exception as e:
            STATUS["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        flush_live_logs()
        if STATUS["synced"]:
            # each job fails on its own: one crash doesn't hold back the others
            run_job("last_stop_loss", STOP_LOSS_MINUTES, lambda: kb.stop_loss(client()))
            run_job("last_guard", GUARD_MINUTES, lambda: kb.guard(client()))
            with LOCK:
                check_sync_stale()
            ok = run_job("last_scan", SCAN_MINUTES, lambda: kb.run_once(client()))
            if ok is not None:
                heartbeat(ok)
        time.sleep(20)


def heartbeat(ok, url=None, opener=None):
    """B1: one ping per finished scan, /fail if it raised. Never raises, never logs the URL, at most
    HC_TIMEOUT_S seconds, in this thread (no thread left behind). Returns True if the ping went out."""
    url = HC_ENGINE_URL if url is None else url
    if not url.startswith("https://"):
        return False
    try:
        (opener or urllib.request.urlopen)(url.rstrip("/") + ("" if ok else "/fail"),
                                           timeout=HC_TIMEOUT_S).close()
        return True
    except Exception as e:
        STATUS["heartbeat_error"] = type(e).__name__      # the type only: the message may hold the URL
        return False


def run_job(stamp, minutes, job):
    """Run job if it is due. None: not due; True: it finished; False: it raised (logged as crash)."""
    if time.time() - STATUS[stamp] < minutes * 60:
        return None
    ok = True
    try:
        with LOCK:
            job()
        STATUS["last_error"] = None
    except Exception as e:
        ok = False
        STATUS["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        traceback.print_exc()
        with LOCK:
            kb.log(["crash", "", "", "", "", "", STATUS["last_error"]])
    STATUS[stamp] = time.time()                    # don't hammer on errors
    return ok


LIVE = None


def flush_live_logs():
    """The live guard thread queues its log rows; write them under the lock so a sync
    can't read and delete the log file in the middle of a write."""
    if LIVE is None:
        return
    rows = LIVE.drain_logs()
    if rows:
        with LOCK:
            for row in rows:
                kb.log(row)


# ---------------------------------------------------------------- sync
def merge_state(saved, live):
    """After a restart the engine may trade a few minutes (self start) before GitHub's saved
    state arrives. Keep both: lists are joined, dicts merged (newer wins), and for the fill
    clock the later time wins, so nothing done since the restart is forgotten."""
    out = dict(saved)
    for key, val in (live or {}).items():
        old = out.get(key)
        if isinstance(val, list) and isinstance(old, list):
            out[key] = old + [v for v in val if v not in old]
        elif isinstance(val, dict) and isinstance(old, dict):
            out[key] = {**old, **val}
        elif key in ("fills_ts", "peak_equity_c", "dd_peak_c") and old:
            out[key] = max(old, val)
        elif key in ("shadow_lf_started", "shadow_lf_ended") and old:
            out[key] = min(old, val)     # the shadow test's clock never restarts after a restart
        elif key in ("day_start_equity_c", "day_stopped") and old is not None \
                and saved.get("day") == (live or {}).get("day"):
            out[key] = old if key == "day_start_equity_c" else (old or val)
        else:
            out[key] = val
    return out


def apply_equity_marks(st, marks):
    """Marks from the full equity history (remote_run.equity_marks), so a lost state never lowers
    a limit's base: the all time peak, today's first reading and (R3) the drawdown peak since
    DD_PEAK_SINCE, the highest suffix peak at or after that time."""
    if marks.get("peak_equity_c"):
        st["peak_equity_c"] = max(st.get("peak_equity_c", 0), marks["peak_equity_c"])
    if marks.get("day_start_equity_c") and marks.get("day") == st.get("day", marks.get("day")):
        st["day"] = marks["day"]
        st["day_start_equity_c"] = marks["day_start_equity_c"]
    since = kb.DD_PEAK_SINCE
    if since and marks.get("suffix_peaks"):
        import datetime as _dt
        t0 = _dt.datetime.fromisoformat(since)
        best = 0
        for t, c in marks["suffix_peaks"]:
            try:
                if _dt.datetime.fromisoformat(t) >= t0:
                    best = max(best, int(c))
            except (TypeError, ValueError):
                continue
        if best:
            same = st.get("dd_peak_since") == since
            st["dd_peak_since"] = since
            st["dd_peak_c"] = max(st.get("dd_peak_c") or 0, best) if same else best


def load_sync_seen():
    """A1 clock: the last sync this engine saw (persisted), or the process start if none is known,
    so a restart with the sync broken does not get another SYNC_STALE_MIN minutes for free."""
    try:
        t = float(json.load(open(SYNC_SEEN_FILE))["t"])
        if 0 < t <= time.time():
            return t
    except Exception:
        pass
    return STATUS["started"]


def note_sync(t=None):
    """A sync reached the engine. kalshi-sync.sh stops when its git pull fails, so a sync here means the
    local repo copy (lease, PAUSED.flag) was just refreshed."""
    STATUS["sync_seen"] = time.time() if t is None else t
    try:
        tmp = SYNC_SEEN_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"t": STATUS["sync_seen"]}, f)
        os.replace(tmp, SYNC_SEEN_FILE)
    except OSError as e:
        STATUS["last_error"] = f"sync_seen not saved: {type(e).__name__}"


def check_sync_stale(now=None):
    """Before each scan: set kb.SYNC_STALE and log when it turns on or off. Returns it."""
    now = time.time() if now is None else now
    seen = STATUS.get("sync_seen") or load_sync_seen()
    STATUS["sync_seen"] = seen
    stale = SYNC_STALE_MIN > 0 and now - seen > SYNC_STALE_MIN * 60
    if stale != kb.SYNC_STALE:
        kb.SYNC_STALE = stale
        mins = int((now - seen) / 60)
        kb.log(["sync_stale_pause" if stale else "sync_stale_clear", "", "", "", "", "",
                f"no sync for {mins} min (limit {SYNC_STALE_MIN}): no new entries until one arrives" if stale
                else f"sync back after {mins} min without one: entries allowed again"])
    return stale


def sync(payload):
    """POST /sync, called only by kalshi-sync.sh right after a successful git pull. It restarts the A1
    clock (note_sync), so never call it by hand without a pull: that would hide a broken sync."""
    note_sync()
    flush_live_logs()
    with LOCK:
        # live only if BOTH this machine's DRY_RUN and the sync's say live: they can never disagree
        # in the dangerous direction (the startup check only vouches for this machine's setting)
        kb.DRY_RUN = bool(payload.get("dry_run", True)) or RENDER_DRY_RUN
        kb.EXTRA_BLOCKED = set(payload.get("blocked") or [])
        kb.EXTRA_TYPE_STATS = payload.get("type_stats") or {}
        STATUS["keepalive"] = bool(payload.get("keepalive", True))

        st = None
        if STATUS.get("state_restored"):
            try:
                st = kb.load_state()
            except kb.StateUnreadable:     # fail closed (R4): the scan won't run; say so loudly and
                STATUS["last_error"] = kb.STATE_UNREADABLE_MSG   # never write over the bad file
                if not STATUS.get("state_unreadable_logged"):
                    STATUS["state_unreadable_logged"] = True
                    kb.log(["STATE_UNREADABLE", "", "", "", "", "", kb.STATE_UNREADABLE_MSG])
        else:                              # first sync after a restart: GitHub's saved state, plus
            st = merge_state(payload.get("state") or {}, restart_local_state())   # anything done since
            STATUS["state_restored"] = True
        if st is not None:
            apply_equity_marks(st, payload.get("equity_marks") or {})
            known = list(st.get("engine_tickers", []))
            known += [t for t in (payload.get("engine_tickers") or []) if t not in known]
            st["engine_tickers"] = known[-500:]
            kb.save_state(st)

        import uuid
        batch_id = uuid.uuid4().hex
        if PERSIST:
            flags = load_flags()
            ack = payload.get("ack")
            paused, _ = reconcile_flag(flags, "pause", bool(payload.get("paused")), ack, batch_id, "paused")
            if paused and not STATUS["pause_reported"]:
                STATUS["last_scan"] = 0.0  # new pause from the repo: scan (and cancel entries) now
            STATUS["pause_reported"] = paused
            location_blocked, cleared = reconcile_flag(flags, "location", bool(payload.get("location_blocked")),
                                                       ack, batch_id, "location block (from the repo)")
            if cleared:
                kb.log(["note", "", "", "", "", "", "location block cleared: flag deleted in the repo"])
            STATUS["location_reported"] = location_blocked
            save_flags(flags)
        else:
            # pause: deleting PAUSED.flag in GitHub resumes a pause we already reported (unchanged default)
            if payload.get("paused"):          # GitHub's kill switch or the stop rule (was ignored once synced)
                open(kb.PAUSE_FLAG, "w").write("paused")
            elif STATUS["pause_reported"] and not payload.get("paused"):
                if os.path.exists(kb.PAUSE_FLAG):
                    os.remove(kb.PAUSE_FLAG)
                STATUS["pause_reported"] = False
            paused = os.path.exists(kb.PAUSE_FLAG)
            if paused and not STATUS["pause_reported"]:
                STATUS["last_scan"] = 0.0      # new pause from GitHub: scan (and cancel entries) now
            if paused:
                STATUS["pause_reported"] = True

            # location block: same hand over as the pause. A block the engine found is reported to the
            # repo; deleting data/LOCATION_BLOCKED.flag there (after checking Kalshi) clears it here.
            if payload.get("location_blocked"):
                if not os.path.exists(kb.LOCATION_FLAG):
                    open(kb.LOCATION_FLAG, "w").write("location block (from GitHub)")
            elif STATUS["location_reported"] and os.path.exists(kb.LOCATION_FLAG):
                os.remove(kb.LOCATION_FLAG)
                STATUS["location_reported"] = False
                kb.log(["note", "", "", "", "", "", "location block cleared: flag deleted in the repo"])
            location_blocked = os.path.exists(kb.LOCATION_FLAG)
            STATUS["location_reported"] = location_blocked

        log_rows = read(kb.LOG_FILE).splitlines()[1:]
        equity_rows = read(kb.EQUITY_FILE).splitlines()
        settlements = []
        if os.path.exists(kb.SETTLE_FILE):
            with open(kb.SETTLE_FILE) as f:
                settlements = list(csv.DictReader(f))
        scan = read(SCAN_FILE)
        extra = {}
        for name, path in (("fill_rows", kb.FILL_FILE), ("clv_rows", kb.CLV_FILE), ("feature_rows", kb.FEATURE_FILE), ("pick_rows", kb.PICK_FILE), ("all_fill_rows", kb.ALL_FILL_FILE), ("certain_rows", kb.CERTAIN_FILE), ("scan_rows", kb.SCANLOG_FILE), ("order_rows", kb.ORDERS_FILE), ("metar_rows", kb.METAR_FILE), ("pred_rows", kb.PRED_FILE), ("book_rows", kb.BOOK_FILE), ("queue_rows", kb.QUEUE_FILE), ("arm_rows", kb.ARMS_FILE), ("shadow_lf_rows", kb.SHADOW_LF_FILE), ("certain_v2_rows", kb.CERTAIN_V2_FILE), ("pick_v2_rows", kb.PICKS_V2_FILE), ("book_flag_rows", kb.BOOK_FLAGS_FILE)):
            extra[name] = list(csv.DictReader(open(path))) if os.path.exists(path) else []

        # Hand over and clear the outbox. The batch stays in PENDING until the next sync
        # proves GitHub committed it (it sends back this batch's id, read from the repo);
        # without that proof the rows are sent again (GitHub drops rows it already has).
        resent = bool(PENDING) and payload.get("ack") != PENDING.get("id")
        if resent:
            log_rows = PENDING["log_rows"] + log_rows
            equity_rows = PENDING["equity_rows"] + equity_rows
            for k in extra:
                extra[k] = PENDING["extra"].get(k, []) + extra[k]
        PENDING.clear()
        PENDING.update(id=batch_id, log_rows=log_rows, equity_rows=equity_rows, extra=extra)
        save_pending()                     # before the files go: a restart now still resends them
        for path in (kb.LOG_FILE, kb.EQUITY_FILE, kb.FILL_FILE, kb.CLV_FILE, kb.FEATURE_FILE, kb.PICK_FILE, kb.ALL_FILL_FILE, kb.CERTAIN_FILE, kb.SCANLOG_FILE, kb.ORDERS_FILE, kb.METAR_FILE, kb.PRED_FILE, kb.BOOK_FILE, kb.QUEUE_FILE, kb.ARMS_FILE, kb.SHADOW_LF_FILE, kb.CERTAIN_V2_FILE, kb.PICKS_V2_FILE, kb.BOOK_FLAGS_FILE):
            if os.path.exists(path):
                os.remove(path)
        first = not STATUS["synced"]
        STATUS["synced"] = True
        # unreadable here: hand back the repo's own copy, so the sync never writes an empty state
        state = kb.load_state() if st is not None else (payload.get("state") or {})

    return {
        "dry_run": kb.DRY_RUN,
        "error": STATUS["last_error"],
        "first_sync_after_restart": first,
        "batch_id": PENDING["id"],
        "resent": resent,
        "log_rows": log_rows,
        "equity_rows": equity_rows,
        "state": state,
        "snapshot": snapshot(state),
        "paused": paused,
        "location_blocked": location_blocked,
        "scan": json.loads(scan) if scan else None,
        "settlements": settlements,
        "fill_rows": extra["fill_rows"],
        "feature_rows": extra["feature_rows"],
        "pick_rows": extra["pick_rows"],
        "all_fill_rows": extra["all_fill_rows"],
        "certain_rows": extra["certain_rows"],
        "scan_rows": extra["scan_rows"],
        "order_rows": extra["order_rows"],
        "metar_rows": extra["metar_rows"],
        "pred_rows": extra["pred_rows"],
        "book_rows": extra["book_rows"],
        "queue_rows": extra["queue_rows"],
        "arm_rows": extra["arm_rows"],
        "shadow_lf_rows": extra["shadow_lf_rows"],
        "certain_v2_rows": extra["certain_v2_rows"],
        "pick_v2_rows": extra["pick_v2_rows"],
        "book_flag_rows": extra["book_flag_rows"],
        "clv_rows": extra["clv_rows"],
        "status": dict(STATUS),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):              # health check and keep awake ping
        since = (round((time.time() - STATUS["last_scan"]) / 60, 1)
                 if STATUS["last_scan"] else None)
        self._send(200, {"ok": True, "synced": STATUS["synced"], "minutes_since_scan": since})

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        if self.path not in ("/sync", "/run"):
            return self._send(404, {"error": "not found"})
        auth = self.headers.get("Authorization", "")
        if not RUN_TOKEN or not hmac.compare_digest(auth, f"Bearer {RUN_TOKEN}"):
            return self._send(401, {"error": "unauthorized"})
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        self._send(200, sync(payload))

    def log_message(self, fmt, *args):
        pass


def keepalive():
    """Free Render instances sleep after 15 minutes without outside requests, which
    stopped the engine for about half of every hour. Calling our own public address
    goes through Render's front door, so it counts as a visit and keeps us awake."""
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url:
        return
    import urllib.request
    while True:
        time.sleep(KEEPALIVE_MINUTES * 60)
        if not STATUS.get("keepalive", True):
            continue                   # GitHub says the month's free hours are nearly used
        try:
            urllib.request.urlopen(url, timeout=30).read()
        except Exception as e:
            print("keepalive failed:", e)


if __name__ == "__main__":
    startup_check()
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=keepalive, daemon=True).start()
    if kb.API_KEY_ID and not kb.API_KEY_ID.startswith("PASTE"):
        LIVE = livewatch.LiveGuard(
            lambda: kb.Kapp(kb.API_KEY_ID, os.path.join(kb.HERE, kb.PRIVATE_KEY_FILE)), kb)
        kb.LIVE_WATCH = LIVE.set_watch
        STATUS["live_guard"] = LIVE.status
        threading.Thread(target=LIVE.run, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print(f"Listening on {port}; scans every {SCAN_MINUTES} min, stop loss every {STOP_LOSS_MINUTES} min")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
