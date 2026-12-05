#!/usr/bin/env bash
# Runs only from kapp-reboot.timer (Sunday 12:30 UTC). Reboots only if an update asked for it.
set -u
if [ -f /var/run/reboot-required ]; then
  logger -t kapp-reboot "reboot required by: $(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null)"
  systemctl reboot
else
  logger -t kapp-reboot "no reboot needed"
fi
