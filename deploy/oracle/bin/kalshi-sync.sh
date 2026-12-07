#!/usr/bin/env bash
# Oracle version of the former GitHub bot.yml sync, run as user kalshi every 30 minutes against the local engine:
# pull the repo, take the engine's rows (remote_run.py, unchanged), save and push with retries,
# and hand alerts and the Sunday report to the root outbox. Needs RUN_TOKEN in /etc/kapp/kalshi.env.
set -u
cd /srv/kalshi/app || exit 1
git config user.name "kapp-engine"; git config user.email "kapp-engine@users.noreply.github.com"
git pull -q --rebase -X theirs || { git rebase --abort 2>/dev/null; exit 1; }
# K2 heartbeat: after a sync that reached GitHub, ping healthchecks.io, which alerts Joan when pings stop
# (VM down, engine hung, push failing). HC_PING_URL comes from /etc/kapp/heartbeat.env (drop-in); no URL, no ping.
# The URL goes to curl on stdin (-K -), so it never shows in ps; 10 s cap and "|| true": never fails or holds up the sync.
heartbeat() {
  [ -n "${HC_PING_URL:-}" ] || return 0
  printf 'url = "%s"\n' "$HC_PING_URL" | curl -fsS -m 10 -o /dev/null -K - || true
}
export ALERT_FILE=/tmp/engine_alert.md REPORT_TITLE_FILE=/tmp/title.txt REPORT_BODY_FILE=/tmp/body.md
ok=0; /srv/kalshi/venv/bin/python remote_run.py || ok=$?
if [ -f "$ALERT_FILE" ]; then
  { echo "Kapp engine alert: $(head -n 1 "$ALERT_FILE")"; tail -n +2 "$ALERT_FILE"; } > "$OUTBOX/alert-$(date +%s).md"
fi
# weekly report: first sync after 6 pm Sunday Pacific, once a week (same rule as the former bot.yml)
week=$(TZ=America/Los_Angeles date +%G-W%V); dow=$(TZ=America/Los_Angeles date +%u); hour=$(TZ=America/Los_Angeles date +%H)
if [ "$dow" = 7 ] && [ "$hour" -ge 18 ] && [ "$(cat data/weekly_last.txt 2>/dev/null)" != "$week" ]; then
  if /srv/kalshi/venv/bin/python weekly_report.py; then
    { cat "$REPORT_TITLE_FILE"; echo; cat "$REPORT_BODY_FILE"; } > "$OUTBOX/weekly-$week.md"
    echo "$week" > data/weekly_last.txt
  fi
fi
git add data/
if ! git diff --cached --quiet; then
  git commit -qm "engine run $(date -u +%Y-%m-%dT%H:%MZ)"
  for i in 1 2 3 4 5; do
    if git pull --rebase -X theirs -q && git push -q; then heartbeat; exit $ok; fi
    git rebase --abort 2>/dev/null || true; sleep $((i * 5))
  done
  echo "could not push data after 5 tries"; exit 1
fi
exit $ok
