#!/usr/bin/env bash
# Step 3 (root): install resource slices, services, timers and helper scripts. Units are installed
# but NOT started: each bot is started by hand after its code, key and checks are in place.
set -euo pipefail
cd "$(dirname "$0")"; source config/settings.env
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

install -m 755 bin/*.sh /usr/local/bin/
for f in systemd/*; do
  [ -f "$f" ] || continue   # unit files only; drop-in folders live in systemd-dropins/ (installed below)
  case "$(basename "$f")" in alpaca-*) case " $BOTS " in *" alpaca "*) ;; *) continue;; esac;; esac   # only bots in BOTS
  case "$(basename "$f")" in kalshi-backtest.*|kapp-backtest.*) [ "${BACKTEST_ON_VM:-yes}" = yes ] || continue;; esac
  sed -e "s/@LIVE_MEMORY_LOW@/$LIVE_MEMORY_LOW/" -e "s/@KALSHI_MEMORY_MAX@/$KALSHI_MEMORY_MAX/" \
      -e "s/@ALPACA_MEMORY_MAX@/$ALPACA_MEMORY_MAX/" -e "s/@BACKTEST_MEMORY_MAX@/$BACKTEST_MEMORY_MAX/" \
      -e "s/@BACKTEST_CPU_QUOTA@/$BACKTEST_CPU_QUOTA/" "$f" > "/etc/systemd/system/$(basename "$f")"
done
# K2: drop-in that gives kalshi-sync the heartbeat URL file (/etc/kapp/heartbeat.env, optional)
install -D -m 644 systemd-dropins/kalshi-sync.service.d/heartbeat.conf /etc/systemd/system/kalshi-sync.service.d/heartbeat.conf
systemctl daemon-reload
# monitoring and backups run from day one; the bots don't
# validate every unit; any error stops the install before anything is enabled
shopt -s nullglob   # missing patterns (no alpaca units, no backtest units) must not stop the script
units=()
for f in /etc/systemd/system/{kapp-,kalshi-,alpaca-}*.{service,timer,slice,path}; do
  [[ $f == *@.service ]] || units+=("$f")
done
shopt -u nullglob
if ! systemd-analyze verify "${units[@]}"; then
  echo "unit validation failed: nothing enabled. Fix the units above and run 03 again."; exit 1
fi
mkdir -p /var/lib/kapp; [ -f /var/lib/kapp/installed ] || touch /var/lib/kapp/installed
# monitoring, alerts, backups and the Sunday reboot window run from day one; the bots don't
systemctl enable --now kapp-health.timer kapp-backup.timer kapp-outbox.path kapp-reboot.timer
echo "install: done. kalshi-engine and kalshi-sync.timer stay off (see CUTOVER.md)."
