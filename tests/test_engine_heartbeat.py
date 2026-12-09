"""B1 (plan parada_sin_github): the engine pings its own healthchecks.io check after every finished
scan, URL/fail when the scan raised; no URL, no ping; a failed ping never stops the engine and never
logs the URL; other jobs (guard, stop loss) do not ping.
Run:  python tests/test_engine_heartbeat.py"""
import os, sys, tempfile, time
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server, engine as kb  # noqa: E402

URL = "https://hc-ping.example/secret-uuid"
calls = []


class Resp:
    def close(self):
        pass


def opener(url, timeout=None):
    calls.append((url, timeout))
    return Resp()


def broken(url, timeout=None):
    raise OSError(f"cannot reach {url}")


# 1. heartbeat(): ok -> URL, failed scan -> URL/fail, timeout <= 5 s
assert server.heartbeat(True, URL, opener) is True
assert server.heartbeat(False, URL, opener) is True
assert calls == [(URL, 5), (URL + "/fail", 5)], calls
assert server.HC_TIMEOUT_S <= 5
print("PASS ping on a finished scan, /fail on a crashed one, 5 s timeout")

# 2. no URL (or not https): nothing sent
calls.clear()
assert server.heartbeat(True, "", opener) is False and server.heartbeat(True, "http://x", opener) is False
assert calls == []
print("PASS no URL, no ping")

# 3. a failed ping never raises and never stores the URL
assert server.heartbeat(True, URL, broken) is False
assert server.STATUS.get("heartbeat_error") == "OSError"
assert "secret" not in str(server.STATUS)
print("PASS failed ping is silent and keeps the URL out of the status")

# 4. through the loop: only the scan pings, once per finished scan, and a crashing scan pings /fail
server.HC_ENGINE_URL = URL
server.urllib.request.urlopen = opener
calls.clear()
for k in ("last_stop_loss", "last_guard", "last_scan"):
    server.STATUS[k] = 0.0
server.STATUS.update(synced=True, started=time.time())
server.flush_live_logs = lambda: None
server.client = lambda: None
kb.stop_loss = lambda k: None
kb.guard = lambda k: None
kb.run_once = lambda k: None
server.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    server.loop()
except StopIteration:
    pass
assert calls == [(URL, 5)], calls
calls.clear()
try:
    server.loop()                      # scan not due again yet: no second ping
except StopIteration:
    pass
assert calls == [], calls
server.STATUS["last_scan"] = 0.0
kb.run_once = lambda k: 1 / 0
try:
    server.loop()
except StopIteration:
    pass
assert calls == [(URL + "/fail", 5)], calls
print("PASS loop: one ping per scan, /fail on a crash, guard and stop loss don't ping")

# 5. the drop-in that gives the engine its URL is optional and separate from the sync's
d = os.path.join(os.path.dirname(server.__file__), "deploy", "oracle", "systemd-dropins",
                 "kalshi-engine.service.d", "heartbeat.conf")
text = open(d).read()
assert "EnvironmentFile=-/etc/kapp/heartbeat-engine.env" in text
print("All engine heartbeat checks passed.")
