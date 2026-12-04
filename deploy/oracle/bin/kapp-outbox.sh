#!/usr/bin/env bash
# Posts each file the bots left in /var/spool/kapp/<bot>/ (first line = title, rest = body), then removes it.
# A file that can't be posted stays for the next try and the unit fails (journal + alert).
set -u
rc=0
for f in /var/spool/kapp/*/*.md; do
  [ -e "$f" ] || continue
  title=$(head -n 1 "$f"); tail -n +2 "$f" > /tmp/kapp-body.md
  if /usr/local/bin/kapp-alert.sh "outbox $(basename "$f")" "$title" /tmp/kapp-body.md; then rm -f "$f"; else rc=1; fi
done
exit $rc
