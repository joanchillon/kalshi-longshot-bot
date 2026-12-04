#!/usr/bin/env bash
# One alert: always written to the journal (priority err) and /var/log/kapp-alerts.log; also opened as a GitHub
# issue (emails Joan) when /etc/kapp/alerts.env has ALERT_REPO and ALERT_GH_TOKEN (Issues-only token).
# Same subject at most once an hour. If posting fails the unit FAILS, so the failure shows in the journal.
set -u
msg="${1:-alert}"; title="${2:-Kapp server alert: $msg}"; body_file="${3:-}"
logger -p user.err -t kapp-alert "$msg"
echo "$(date -u +%FT%TZ) $msg" >> /var/log/kapp-alerts.log
mkdir -p /var/lib/kapp
stamp=/var/lib/kapp/alert-$(printf '%s' "$title" | md5sum | cut -c1-12)
if [ -z "$body_file" ] && [ -f "$stamp" ] && [ $(( $(date +%s) - $(stat -c %Y "$stamp") )) -lt 3600 ]; then exit 0; fi
[ -r /etc/kapp/alerts.env ] || { logger -p user.warning -t kapp-alert "no /etc/kapp/alerts.env: journal only"; exit 0; }
source /etc/kapp/alerts.env
if [ -z "${ALERT_REPO:-}" ] || [ -z "${ALERT_GH_TOKEN:-}" ]; then
  logger -p user.warning -t kapp-alert "alerts.env incomplete: journal only"; exit 0
fi
if [ -n "$body_file" ]; then body=$(cat "$body_file"); else
  body=$(printf 'Host %s, %s UTC\n\n%s\n\nRecent log:\n```\n%s\n```\n' "$(hostname)" "$(date -u '+%F %T')" "$msg" \
         "$(journalctl -n 30 --no-pager -o cat 2>/dev/null | grep -viE 'key|token|secret|password' | tail -30)")
fi
if jq -n --arg t "$title" --arg b "$body" '{title:$t, body:$b}' |
   curl -fsS -m 20 -X POST -H "Authorization: Bearer $ALERT_GH_TOKEN" -H "Accept: application/vnd.github+json" \
        "https://api.github.com/repos/$ALERT_REPO/issues" -d @- >/dev/null; then
  touch "$stamp"
else
  logger -p user.err -t kapp-alert "FAILED to post alert to GitHub: $msg"; exit 1
fi
