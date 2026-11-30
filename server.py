"""
Tiny web server that runs the bot once per request.

Hosted on Render (free, Oregon). GitHub Actions calls POST /run every hour,
sends the saved state, and gets back the log lines and new state, which it
commits to data/. Render's free disk is wiped on sleep, so all memory lives
in the GitHub repo.

Protected by RUN_TOKEN: requests without it are refused, so nobody else can
trigger bets.
"""

import hmac
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import kalshi_bot as kb

RUN_TOKEN = os.environ.get("RUN_TOKEN", "")
LOCK = threading.Lock()


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def run_bot(payload):
    tmp = tempfile.mkdtemp()
    kb.DATA_DIR = tmp
    kb.LOG_FILE = os.path.join(tmp, "bot_log.csv")
    kb.EQUITY_FILE = os.path.join(tmp, "equity.csv")
    kb.STATE_FILE = os.path.join(tmp, "state.json")
    kb.PAUSE_FLAG = os.path.join(tmp, "PAUSED.flag")
    kb.SETTLE_FILE = os.path.join(tmp, "settlements.csv")

    with open(kb.STATE_FILE, "w") as f:
        json.dump(payload.get("state") or {"peak_equity_c": 0}, f)
    if payload.get("paused"):
        open(kb.PAUSE_FLAG, "w").write("paused")

    kb.load_config()
    kb.load_env()
    kb.EXTRA_BLOCKED = set(payload.get("blocked") or [])
    if "dry_run" in payload:                 # GitHub's DRY_RUN variable decides
        kb.DRY_RUN = bool(payload["dry_run"])
    client = kb.Kalshi(kb.API_KEY_ID, os.path.join(kb.HERE, kb.PRIVATE_KEY_FILE))
    try:
        kb.run_once(client)
        error = None
    except Exception as e:  # report, don't crash the server
        error = str(e)[:300]

    log_lines = read(kb.LOG_FILE).splitlines()[1:]          # drop header
    scan = read(os.path.join(tmp, "last_scan.json"))
    settlements = []
    if os.path.exists(kb.SETTLE_FILE):
        import csv
        with open(kb.SETTLE_FILE) as f:
            settlements = list(csv.DictReader(f))
    return {
        "dry_run": kb.DRY_RUN,
        "error": error,
        "log_rows": log_lines,
        "equity_rows": read(kb.EQUITY_FILE).splitlines(),
        "state": json.loads(read(kb.STATE_FILE) or "{}"),
        "paused": os.path.exists(kb.PAUSE_FLAG),
        "scan": json.loads(scan) if scan else None,
        "settlements": settlements,
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, {"ok": True})        # health check / wake up

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"error": "not found"})
        auth = self.headers.get("Authorization", "")
        if not RUN_TOKEN or not hmac.compare_digest(auth, f"Bearer {RUN_TOKEN}"):
            return self._send(401, {"error": "unauthorized"})
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        if not LOCK.acquire(blocking=False):
            return self._send(409, {"error": "a run is already in progress"})
        try:
            self._send(200, run_bot(payload))
        finally:
            LOCK.release()

    def log_message(self, fmt, *args):
        print(fmt % args)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    print(f"Listening on {port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
