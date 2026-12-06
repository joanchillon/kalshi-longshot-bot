"""K19: kapp-check.sh reports the lease source. LEASE_FILE is no longer called a demo setting; the report
shows its path, the owner in the file and its age, says when the file is missing (no orders) and when
LEASE_FILE is not set (public URL). Runs the real lease_report function with fake env files.
Needs bash (always there on Linux CI); the run part is skipped where bash is missing."""
import os, re, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "deploy", "oracle", "bin", "kapp-check.sh")
src = open(SCRIPT, encoding="utf-8").read()

assert "LEASE_FILE is set (demo/test setting)" not in src and "KAPP_API_BASE LEASE_FILE" not in src
assert 'grep -q "^KAPP_API_BASE=" /etc/kapp/$bot.env 2>/dev/null && echo "KAPP_API_BASE is set (demo/test setting)"' in src
assert "lease_report /etc/kapp/$bot.env" in src
for name in ("README.md", "CUTOVER.md"):
    doc = open(os.path.join(ROOT, "deploy", "oracle", name), encoding="utf-8").read()
    assert "LEASE_FILE=/srv/kalshi/app/data/lease.json" in doc, name
assert "Not enabled. To enable" not in open(os.path.join(ROOT, "deploy", "oracle", "README.md"), encoding="utf-8").read()

bash = shutil.which("bash")
if not bash:
    print("bash not found: lease_report run skipped (it runs on CI)."); sys.exit(0)
func = re.search(r"lease_report\(\) \{.*?\n\}", src, re.S).group(0)
d = tempfile.mkdtemp()


def report(env_lines):
    env = os.path.join(d, "kalshi.env")
    open(env, "w", newline="\n").write("\n".join(env_lines) + "\n")
    r = subprocess.run([bash, "-c", f"{func}\nlease_report '{env}'"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


lease = os.path.join(d, "lease.json").replace("\\", "/")
open(lease, "w").write('{"owner": "oracle-kapp-main"}\n')
out = report(["DRY_RUN=false", "ENGINE_HOST_ID=oracle-kapp-main", f"LEASE_FILE={lease}"])
assert f"LEASE_FILE={lease}" in out and "owner oracle-kapp-main" in out and "s ago" in out, out
assert "demo" not in out, out
out = report([f"LEASE_FILE={d}/nope.json"])
assert "MISSING" in out and "no new orders" in out, out
out = report(["DRY_RUN=false"])
assert "not set" in out and "public" in out, out
out = report([f"LEASE_FILE={d}/old.json", f"LEASE_FILE={lease}"])    # the last line wins, like systemd
assert f"LEASE_FILE={lease}" in out, out
print("All kapp-check lease checks passed.")
