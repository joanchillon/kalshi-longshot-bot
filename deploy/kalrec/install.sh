#!/usr/bin/env bash
# kalrec step 2 (run as root on the VM after harden.sh, from the folder copied by scp: ~/kalrec-src).
# Creates the kalrec user (no sudo, no shell), /srv/kalrec, a venv with oci and requests (plus the msvcrt shim that
# lip_recorder.py and hourly_wx.py need on Linux), installs the code read only
# (owned by root), checks the third party recorders' sha256, installs the systemd units and starts them.
# Safe to run again (it replaces the code and the units, never the data or the state).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
SRC=$(cd "$(dirname "$0")/../.." && pwd)          # the copied repo root (has tools/ and deploy/)
R=/srv/kalrec
[ -f "$SRC/tools/recorder/uploader.py" ] || { echo "tools/recorder not found under $SRC"; exit 1; }
( cd "$SRC/tools/recorder/external" && sha256sum -c --strict SHA256SUMS ) \
  || { echo "third party recorder sha256 does not match: nothing installed"; exit 1; }

# --- user: system account, no shell, no sudo, home is the data root
id kalrec >/dev/null 2>&1 || useradd --system --home-dir "$R" --no-create-home --shell /usr/sbin/nologin --user-group kalrec
for g in sudo admin adm; do gpasswd -d kalrec "$g" >/dev/null 2>&1 || true; done

# --- folders: code and venv belong to root (kalrec can't change them); data, outbox, state and run to kalrec
install -d -m 755 -o root -g root "$R" "$R/app" "$R/app/external" "$R/app/deploy"
install -d -m 750 -o kalrec -g kalrec "$R/data" "$R/data/rec_publica" "$R/data/portwatch" \
  "$R/data/lip_recorder" "$R/data/kbook" "$R/data/hourly_wx" "$R/outbox" "$R/state" "$R/run"
# portwatch_rec.py writes to the fixed relative path D:/Research/kalshi/data/raw/portwatch (see README)
install -d -m 750 -o kalrec -g kalrec "$R/run/portwatch" "$R/run/portwatch/D:" "$R/run/portwatch/D:/Research" \
  "$R/run/portwatch/D:/Research/kalshi" "$R/run/portwatch/D:/Research/kalshi/data" "$R/run/portwatch/D:/Research/kalshi/data/raw"
ln -sfn "$R/data/portwatch" "$R/run/portwatch/D:/Research/kalshi/data/raw/portwatch"
chown -h kalrec:kalrec "$R/run/portwatch/D:/Research/kalshi/data/raw/portwatch"

install -m 644 -o root -g root "$SRC/tools/recorder/uploader.py" "$SRC/tools/recorder/watchdog.py" \
  "$SRC/tools/recorder/requirements.txt" "$R/app/"
install -m 644 -o root -g root "$SRC/tools/recorder/external/rec_publica.py" "$SRC/tools/recorder/external/portwatch_rec.py" \
  "$SRC/tools/recorder/external/lip_recorder.py" "$SRC/tools/recorder/external/hourly_wx.py" \
  "$SRC/tools/recorder/external/SHA256SUMS" "$R/app/external/"
install -m 755 -o root -g root "$SRC/deploy/kalrec/kalrec-set-hc.sh" "$R/app/deploy/"
( cd "$R/app/external" && sha256sum -c --strict SHA256SUMS )
if [ -f "$SRC/VERSION" ]; then install -m 644 "$SRC/VERSION" "$R/app/VERSION"; else date -u +unknown-%FT%TZ > "$R/app/VERSION"; fi

# --- venv (root owned): oci for the uploader, requests for lip_recorder.py and hourly_wx.py
[ -x "$R/venv/bin/python" ] || python3 -m venv "$R/venv"
"$R/venv/bin/pip" install -q --upgrade pip
"$R/venv/bin/pip" install -q -r "$R/app/requirements.txt"
# msvcrt shim (flock): the two recorders import msvcrt for their single instance lock and are never edited here.
# It goes into the venv's site-packages, so it is found with python -I (which ignores PYTHONPATH and the script folder).
SITE=$("$R/venv/bin/python" -I -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
install -m 644 -o root -g root "$SRC/tools/recorder/shim/msvcrt.py" "$SITE/msvcrt.py"
"$R/venv/bin/python" -I -c "import oci, requests, msvcrt; print('oci', oci.__version__, 'requests', requests.__version__, 'shim', msvcrt.__file__)"

# --- settings without secrets; hc.env (the ping URL) is written only by Joan with kalrec-set-hc.sh
install -d -m 700 -o root -g root /etc/kalrec
[ -f /etc/kalrec/kalrec.env ] || printf 'KALREC_ROOT=/srv/kalrec\nKALREC_BUCKET=kalshi-rec\n' > /etc/kalrec/kalrec.env
chmod 600 /etc/kalrec/kalrec.env

# --- systemd units
install -m 644 -o root -g root "$SRC"/deploy/kalrec/systemd/kalrec-* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now kalrec-diskguard.path
systemctl enable --now kalrec-rec-publica.service kalrec-lip.service kalrec-hourly-wx.service
systemctl enable --now kalrec-portwatch.timer kalrec-portwatch-check.timer kalrec-uploader.timer kalrec-watchdog.timer
systemctl start kalrec-portwatch.service || echo "first portwatch capture failed: see journalctl -u kalrec-portwatch"
systemctl --no-pager --lines=0 status kalrec-rec-publica.service kalrec-lip.service kalrec-hourly-wx.service || true
systemctl list-timers 'kalrec-*' --no-pager
[ -f /etc/kalrec/hc.env ] || echo "next: Joan runs  sudo $R/app/deploy/kalrec-set-hc.sh  (the watchdog pings nothing until then)"
echo "install: done ($(cat $R/app/VERSION))"
