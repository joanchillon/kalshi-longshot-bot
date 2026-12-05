#!/usr/bin/env bash
# Every 5 minutes: enabled services running, restart limits not hit, memory, swap, disk, last backup age.
# Exits non-zero when it could not raise an alert, so its own unit fails and alerts too.
set -u
problems=()
for u in kalshi-engine.service alpaca-engine.service kalshi-sync.timer kapp-backup.timer kapp-outbox.path kapp-reboot.timer; do
  if systemctl is-enabled --quiet "$u" 2>/dev/null; then
    systemctl is-active --quiet "$u" || problems+=("$u is enabled but $(systemctl is-active "$u" 2>/dev/null)")
    [ "$(systemctl show -p Result --value "$u")" = "start-limit-hit" ] && problems+=("$u hit its restart limit")
  fi
done
for u in kalshi-sync.service kapp-backup.service kalshi-backtest.service kapp-outbox.service; do
  systemctl is-failed --quiet "$u" && problems+=("$u last run failed")
done
avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
low_mb=$(awk '/MemTotal/ {t=int($2/1024*8/100); print (t<100)?100:t}' /proc/meminfo)   # 8% of RAM, at least 100 MB
[ "$avail_mb" -lt "$low_mb" ] && problems+=("low memory: ${avail_mb} MB available")
swap_used=$(free -m | awk '/Swap/ {print ($2>0)? int($3*100/$2) : 0}')
[ "$swap_used" -gt 50 ] && problems+=("swap ${swap_used}% used")
disk=$(df --output=pcent / | tail -1 | tr -dc 0-9)
[ "$disk" -gt 80 ] && problems+=("disk ${disk}% full")
# backups: a missing or incomplete backup is a failure (after a 36 h grace period from install)
if systemctl is-enabled --quiet kapp-backup.timer; then
  installed=$(stat -c %Y /var/lib/kapp/installed 2>/dev/null || date +%s)
  latest=$(ls -d /var/backups/kapp/20* 2>/dev/null | sort | tail -1)
  if [ -z "$latest" ]; then
    [ $(( $(date +%s) - installed )) -gt 129600 ] && problems+=("no backup exists")
  elif [ ! -s "$latest/SHA256SUMS" ] || ! (cd "$latest" && sha256sum -c --quiet SHA256SUMS >/dev/null 2>&1); then
    problems+=("latest backup $(basename "$latest") is missing its checksum or fails it")
  elif [ $(( $(date +%s) - $(stat -c %Y "$latest") )) -gt 129600 ]; then
    problems+=("last backup older than 36 hours")
  fi
fi
mkdir -p /var/lib/kapp; date -u +%FT%TZ > /var/lib/kapp/heartbeat
rc=0
for p in "${problems[@]}"; do /usr/local/bin/kapp-alert.sh "$p" || rc=1; done
exit $rc
