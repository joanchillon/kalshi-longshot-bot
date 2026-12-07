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

# Kalshi only (plan limpieza_alpaca, Dec 7 2026): nothing of Alpaca in the package except true facts about the
# shared Oracle infrastructure (subnet, free quota, the other VM). Any other mention fails.
import re
ALLOWED_ALPACA = {
    "01-harden.sh": ["security list is shared with the Alpaca VM"],
    "config/settings.env": ["Alpaca has its own VM and its own plan"],
    "README.md": ["Alpaca has its own VM and its own plan; nothing of", "Alpaca is in this package (removed",
                  "(shared with alpaca-bot)", "47 GB (alpaca-bot boot)", "(alpaca-bot, kapp-main)",
                  "shared with alpaca-bot and is not changed", "Kalshi and Alpaca share no code",
                  "The existing Alpaca VM is not changed"],
}
for d, _, files in os.walk(DEP):
    for n in files:
        rel = os.path.relpath(os.path.join(d, n), DEP).replace(os.sep, "/")
        assert "alpaca" not in rel.lower(), f"{rel}: Alpaca file in the Kalshi deploy package"
        for i, line in enumerate(open(os.path.join(d, n), encoding="utf-8"), 1):
            if "alpaca" in line.lower():
                assert any(a in line for a in ALLOWED_ALPACA.get(rel, [])), f"{rel}:{i} mentions Alpaca: {line.strip()}"

# every setting the setup scripts read exists in settings.env (they run with set -u: a missing one stops them)
settings = open(os.path.join(DEP, "config", "settings.env"), encoding="utf-8").read()
defined = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", settings, re.M))
SHELL_VARS = {"SSH_CLIENT"}                      # set by sshd, not a setting
for f in ("01-harden.sh", "02-users.sh", "03-install.sh"):
    used = set(re.findall(r"\$\{?([A-Z][A-Z0-9_]*)", open(os.path.join(DEP, f), encoding="utf-8").read()))
    missing = used - defined - SHELL_VARS
    assert not missing, f"{f} reads {sorted(missing)}, not in config/settings.env"
# every @PLACEHOLDER@ in a unit is filled by 03-install.sh, and every fill has a setting
placeholders = set()
for n in os.listdir(units):
    placeholders |= set(re.findall(r"@([A-Z_]+)@", open(os.path.join(units, n), encoding="utf-8").read()))
fills = set(re.findall(r"s/@([A-Z_]+)@/\$\1/", install))
assert placeholders <= fills, f"placeholders without a sed in 03-install.sh: {sorted(placeholders - fills)}"
assert fills <= defined, f"03-install.sh fills from missing settings: {sorted(fills - defined)}"

# shell syntax of every script in the package
if bash:
    for f in ("01-harden.sh", "02-users.sh", "03-install.sh") + tuple(
            "bin/" + n for n in sorted(os.listdir(os.path.join(DEP, "bin"))) if n.endswith(".sh")):
        r = subprocess.run([bash, "-n", os.path.join(DEP, f)], capture_output=True, text=True)
        assert r.returncode == 0, (f, r.stderr)

print("All deploy layout checks passed.")
