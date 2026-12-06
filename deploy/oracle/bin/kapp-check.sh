#!/usr/bin/env bash
# Read-only report of the server's setup. Changes nothing. Run: sudo kapp-check.sh
section() { echo; echo "== $*"; }
# K19: where the engine reads the production lease. LEASE_FILE (this machine's synced copy of
# data/lease.json) is the production setting once the repo can go private; without it the engine
# reads the public raw URL. Shows the path, the owner in the file and how old the file is.
lease_report() {
  local lf
  lf=$(grep -h "^LEASE_FILE=" "$1" 2>/dev/null | tail -1 | cut -d= -f2-)
  if [ -z "$lf" ]; then
    echo "LEASE_FILE not set: lease read from the public GitHub URL (breaks if the repo goes private)"
  elif [ -f "$lf" ]; then
    echo "LEASE_FILE=$lf"
    echo "lease file: owner $(grep -o '"owner": *"[^"]*"' "$lf" | cut -d'"' -f4), last changed $(( $(date +%s) - $(stat -c %Y "$lf") )) s ago (the copy is as fresh as the last sync pull: see the code line)"
  else
    echo "LEASE_FILE=$lf MISSING: the engine sends no new orders (fails closed)"
  fi
}
section machine;  uname -m; lsb_release -ds 2>/dev/null; python3 --version; nproc; free -h | head -3; df -h / | tail -1
section ssh;      sshd -T 2>/dev/null | grep -E '^(passwordauthentication|permitrootlogin|allowusers|kbdinteractiveauthentication|pubkeyauthentication) '
section "firewall IPv4"; iptables -S INPUT
section "firewall IPv6"; ip6tables -S INPUT
section listening; ss -ltnp | awk 'NR>1 {print $4, $6}'
section "reboot policy"
grep -h Automatic-Reboot /etc/apt/apt.conf.d/* 2>/dev/null
systemctl show kapp-reboot.timer -p TimersCalendar -p NextElapseUSecRealtime 2>/dev/null
systemd-analyze calendar 'Sun *-*-* 12:30:00 UTC' 2>/dev/null | grep -E 'Next|Normalized'
[ -f /var/run/reboot-required ] && echo "reboot pending" || echo "no reboot pending"
for bot in kalshi alpaca; do
  id "$bot" >/dev/null 2>&1 || continue
  section "$bot"
  id "$bot" 2>/dev/null; stat -c '%a %U:%G %n' /srv/$bot /etc/kapp/$bot.env /var/spool/kapp/$bot 2>/dev/null
  grep -q '^DRY_RUN=true' /etc/kapp/$bot.env 2>/dev/null && echo "DRY_RUN=true" || echo "DRY_RUN is NOT true"
  for v in ENGINE_HOST_ID; do grep -h "^$v=" /etc/kapp/$bot.env 2>/dev/null; done
  grep -qE '^(K_API_KEY_ID|K_PRIVATE_KEY)=.+' /etc/kapp/$bot.env 2>/dev/null && echo "trading key: PRESENT" || echo "trading key: none"
  [ -s /etc/kapp/$bot-key.pem ] && stat -c 'key file: %a %U:%G %n' /etc/kapp/$bot-key.pem
  grep -q "^KAPP_API_BASE=" /etc/kapp/$bot.env 2>/dev/null && echo "KAPP_API_BASE is set (demo/test setting)"
  lease_report /etc/kapp/$bot.env
  [ -d /srv/$bot/app/.git ] && sudo -u $bot git -C /srv/$bot/app log -1 --format='code: %h %cd' 2>/dev/null
  [ -x /srv/$bot/venv/bin/python ] && sudo -u $bot /srv/$bot/venv/bin/pip list 2>/dev/null | grep -iE '^(requests|cryptography|websocket-client|cffi) '
done
section "services: state, restarts, limits, memory"
for u in kalshi-engine alpaca-engine kalshi-sync kalshi-backtest kapp-health kapp-backup kapp-outbox kapp-reboot; do
  systemctl show "$u.service" -p Id -p ActiveState -p UnitFileState -p NRestarts -p Result -p StartLimitBurst \
    -p StartLimitIntervalUSec -p MemoryMax -p MemoryCurrent -p OnFailure 2>/dev/null | paste -sd' '
done
section "slices"
systemctl show kapp-live.slice -p MemoryLow -p MemoryCurrent -p CPUWeight 2>/dev/null | paste -sd' '
systemctl show kapp-backtest.slice -p MemoryHigh -p MemoryMax -p MemorySwapMax -p CPUQuotaPerSecUSec -p CPUWeight -p MemoryCurrent 2>/dev/null | paste -sd' '
section timers; systemctl list-timers 'kalshi-*' 'kapp-*' --all --no-pager 2>/dev/null
section backups
ls -ld /var/backups/kapp/20* 2>/dev/null | tail -3
latest=$(ls -d /var/backups/kapp/20* 2>/dev/null | sort | tail -1)
if [ -n "$latest" ]; then (cd "$latest" && ls -lh && sha256sum -c SHA256SUMS); else echo "NO BACKUP YET"; fi
ls -d /var/backups/kapp/.tmp-* 2>/dev/null && echo "unfinished runs present (ignored, cleaned after 2 h)"
section alerts; tail -5 /var/log/kapp-alerts.log 2>/dev/null; journalctl -t kapp-alert -p err --since -1d --no-pager 2>/dev/null | tail -5
section fail2ban; fail2ban-client status sshd 2>/dev/null | tail -3
section health; cat /var/lib/kapp/heartbeat 2>/dev/null
