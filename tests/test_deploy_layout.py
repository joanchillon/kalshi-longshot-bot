"""Oracle deploy package layout (K2): scripts parse, systemd/ holds only unit files (03-install.sh copies every
entry there with sed, a folder would stop the install), and the heartbeat drop-in is installed explicitly."""
import os, shutil, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEP = os.path.join(ROOT, "deploy", "oracle")

units = os.path.join(DEP, "systemd")
for n in os.listdir(units):
    assert os.path.isfile(os.path.join(units, n)), f"deploy/oracle/systemd/{n} is not a file; drop-ins go in systemd-dropins/"

dropin = os.path.join(DEP, "systemd-dropins", "kalshi-sync.service.d", "heartbeat.conf")
lines = [l.strip() for l in open(dropin, encoding="utf-8") if l.strip() and not l.strip().startswith("#")]
assert lines == ["[Service]", "EnvironmentFile=-/etc/kapp/heartbeat.env"], lines

install = open(os.path.join(DEP, "03-install.sh"), encoding="utf-8").read()
assert '[ -f "$f" ] || continue' in install
assert ("install -D -m 644 systemd-dropins/kalshi-sync.service.d/heartbeat.conf "
        "/etc/systemd/system/kalshi-sync.service.d/heartbeat.conf") in install
assert install.index("heartbeat.conf") < install.index("systemctl daemon-reload")

for f in ("03-install.sh", "bin/kalshi-sync.sh"):
    assert b"\r" not in open(os.path.join(DEP, f), "rb").read(), f"{f} has Windows line endings"

bash = shutil.which("bash")
if bash:
    for f in ("03-install.sh", "bin/kalshi-sync.sh"):
        r = subprocess.run([bash, "-n", os.path.join(DEP, f)], capture_output=True, text=True)
        assert r.returncode == 0, (f, r.stderr)
else:
    print("bash not found: syntax check skipped (it runs on CI).")
print("All deploy layout checks passed.")
