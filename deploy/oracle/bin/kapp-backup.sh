#!/usr/bin/env bash
# Daily local archive of each bot's recovery state. Atomic: written to a .part file, checked with tar -t,
# checksummed, then renamed. A crash leaves only a .part file, never a file that looks valid.
# Secrets (/etc/kapp/*.env) are never archived. Off-machine copies: each bot's private repo (pushed every sync).
#
# Kalshi recovery state (from the code): ENGINE_DATA_DIR=/srv/kalshi/data holds state.json (peak equity, our
# tickers, add-ons, open orders, fills done), engine_log, picks, scan and fill logs between syncs; the repo
# checkout /srv/kalshi/app/data holds the committed copy plus sync_ack.txt and lease.json. Positions and orders
# themselves live on the exchange. Alpaca's server keeps no local state (orders tagged by client id, positions
# and heartbeat on Alpaca); its bot data lives in its repo.
set -euo pipefail
# Publication is one atomic step: each run is built in /var/backups/kapp/.tmp-<stamp>/ (archives + SHA256SUMS,
# both verified), then that directory is renamed to /var/backups/kapp/<stamp>/. A directory without the leading
# dot always holds a complete, verified set; an interrupted run leaves only a .tmp- directory, which is ignored
# and cleaned later.
dest=/var/backups/kapp; mkdir -p "$dest"; chmod 700 "$dest"
stamp=$(date -u +%Y%m%dT%H%M%SZ); work="$dest/.tmp-$stamp"; mkdir "$work"
fail() { rm -rf "$work"; /usr/local/bin/kapp-alert.sh "backup failed: $1" || true; exit 1; }
archive() {  # name, then paths relative to /srv
  local name=$1; shift
  local paths=(); for p in "$@"; do [ -e "/srv/$p" ] && paths+=("$p"); done
  [ ${#paths[@]} -gt 0 ] || return 0
  tar -czf "$work/$name.tgz" -C /srv --exclude='backtest_*' --exclude='research' "${paths[@]}" || fail "$name tar"
  tar -tzf "$work/$name.tgz" >/dev/null || fail "$name unreadable"
}
archive kalshi kalshi/data kalshi/app/data
archive alpaca alpaca/data alpaca/app/data
ls "$work"/*.tgz >/dev/null 2>&1 || fail "nothing to back up"
(cd "$work" && sha256sum *.tgz > SHA256SUMS && sha256sum -c --quiet SHA256SUMS) || fail "checksum"
sync -f "$work" 2>/dev/null || sync
mv -T "$work" "$dest/$stamp"                              # the single publishing step
find "$dest" -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime +7 -exec rm -rf {} +
find "$dest" -mindepth 1 -maxdepth 1 -type d -name '.tmp-*' -mmin +120 -exec rm -rf {} +
