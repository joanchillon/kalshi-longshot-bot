#!/usr/bin/env bash
# Joan stores the healthchecks.io ping URL of the kalrec check (not the engine's K2 check) on the VM.
# Run through Cloud Shell: ~/kalrec-ssh.sh -t sudo /srv/kalrec/app/deploy/kalrec-set-hc.sh
# The URL is asked with a hidden prompt and written only to /etc/kalrec/hc.env (600 root). Never shown.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
read -rsp "healthchecks ping URL for kalrec (hidden): " url; echo
[[ $url =~ ^https://hc-ping\.com/[A-Za-z0-9/_-]+$ ]] || { unset url; echo "that does not look like an hc-ping.com URL; nothing saved"; exit 1; }
install -d -m 700 -o root -g root /etc/kalrec
tmp=$(mktemp /etc/kalrec/.hc.XXXXXX); chmod 600 "$tmp"
printf 'HC_URL=%s\n' "$url" > "$tmp"; unset url
mv "$tmp" /etc/kalrec/hc.env; chown root:root /etc/kalrec/hc.env; chmod 600 /etc/kalrec/hc.env
systemctl start kalrec-watchdog.service || true
echo "OK: saved in /etc/kalrec/hc.env (600 root). Check healthchecks.io shows a ping in the next minutes."
