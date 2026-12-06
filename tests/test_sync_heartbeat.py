"""K2 heartbeat in deploy/oracle/bin/kalshi-sync.sh: runs the real heartbeat() function with a fake curl.
Needs bash (always there on Linux CI). Skips with a message where bash is missing."""
import os, re, shutil, stat, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNC = os.path.join(ROOT, "deploy", "oracle", "bin", "kalshi-sync.sh")
src = open(SYNC, encoding="utf-8").read()

# heartbeat runs only in the "push worked" branch, right before exiting with the engine's status
assert "then heartbeat; exit $ok; fi" in src
assert src.count("heartbeat() {") == 1 and len(re.findall(r"\bheartbeat;", src)) == 1, "defined once, called once"
assert "|| true" in re.search(r"heartbeat\(\) \{.*?\n\}", src, re.S).group(0)

bash = shutil.which("bash")
if not bash:
    print("bash not found: heartbeat run tests skipped (they run on CI)."); sys.exit(0)

func = re.search(r"heartbeat\(\) \{.*?\n\}", src, re.S).group(0)
d = tempfile.mkdtemp()
log = os.path.join(d, "curl.log")
fake = os.path.join(d, "curl")
open(fake, "w", newline="\n").write(
    '#!/usr/bin/env bash\n'
    'echo "ARGS: $*" >> "$CURL_LOG"; echo "STDIN: $(cat)" >> "$CURL_LOG"\n'
    'exit "${CURL_EXIT:-0}"\n')
os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
URL = "https://hc-ping.com/00000000-test-only"


def run(url=None, curl_exit=0):
    if os.path.exists(log):
        os.remove(log)
    env = dict(os.environ, PATH=d + os.pathsep + os.environ.get("PATH", ""), CURL_LOG=log, CURL_EXIT=str(curl_exit))
    env.pop("HC_PING_URL", None)
    if url is not None:
        env["HC_PING_URL"] = url
    script = f"set -u\n{func}\nheartbeat; echo rc=$?"
    r = subprocess.run([bash, "-c", script], env=env, capture_output=True, text=True, timeout=30)
    return r.stdout.strip(), (open(log).read() if os.path.exists(log) else "")


out, called = run(None)                     # no URL: nothing happens, no curl call
assert out == "rc=0" and called == "", (out, called)
out, called = run("")                       # empty URL: same
assert out == "rc=0" and called == "", (out, called)
out, called = run(URL)                      # URL: one call, URL only on stdin, never in the arguments
assert out == "rc=0", out
args = [l for l in called.splitlines() if l.startswith("ARGS:")]
assert len(args) == 1 and URL not in args[0], called
assert "-m 10" in args[0] and "-K -" in args[0] and "-fsS" in args[0], args
assert f'STDIN: url = "{URL}"' in called, called
out, _ = run(URL, curl_exit=28)             # curl timeout or error: heartbeat still returns 0
assert out == "rc=0", out
print("All sync heartbeat checks passed.")
