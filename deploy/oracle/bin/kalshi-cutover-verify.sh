#!/usr/bin/env bash
# Cutover checks on the Oracle VM (sudo). Any failed check prints FAIL and exits 1: stop the cutover.
#   pre   run after EACH of the two final Render syncs (CUTOVER C3), before Render is suspended
#   post  run after Oracle's first practice-mode sync (CUTOVER C8), before going live
set -u
mode=${1:-}; app=/srv/kalshi/app; keep=/var/lib/kapp/cutover; mkdir -p "$keep"
fails=0; ok() { echo "ok   $*"; }; bad() { echo "FAIL $*"; fails=$((fails+1)); }
asK() { sudo -u kalshi "$@"; }
py() { asK /srv/kalshi/venv/bin/python -c "$1"; }

case "$mode" in
pre)
  # 1. Oracle's copy of the repo is exactly GitHub's main
  asK git -C "$app" checkout -q main && asK git -C "$app" pull -q --ff-only || bad "git pull"
  local_head=$(asK git -C "$app" rev-parse HEAD); remote_head=$(asK git -C "$app" ls-remote origin refs/heads/main | cut -f1)
  [ "$local_head" = "$remote_head" ] && ok "repo copy at main $local_head" || bad "repo copy $local_head != origin/main $remote_head"
  # 2. the snapshot the final Render sync wrote, its age and that the exchange answered
  snap=$app/data/engine_snapshot.json
  [ -s "$snap" ] || { bad "no data/engine_snapshot.json"; exit 1; }
  py "import json,sys,datetime as d; s=json.load(open('$snap'))
age=(d.datetime.utcnow()-d.datetime.strptime(s['time'],'%Y-%m-%dT%H:%M:%SZ')).total_seconds()/60
print('snapshot host', s.get('host') or '(unset)', 'age %.0f min'%age, 'positions', len(s.get('positions',[])), 'resting', len(s.get('resting_orders',[])))
sys.exit(0 if age<15 and 'error' not in s else 1)" && ok "snapshot fresh and complete" || bad "snapshot stale or the exchange did not answer"
  # 2b. Render itself reports that it no longer holds the lease (it can't submit orders)
  py "import json,sys; s=json.load(open('$snap')); sys.exit(0 if s.get('host')=='render' and s.get('lease_held') is False else 1)" \
    && ok "Render's own final snapshot: lease_held false" || bad "Render still reports holding the lease (wait for the cache, sync again)"
  # 3. state.json in the repo is exactly the state Render handed over
  py "import json,sys,hashlib; s=json.load(open('$snap')); st=json.load(open('$app/data/state.json'))
h=hashlib.sha256(json.dumps(st,sort_keys=True,separators=(',',':')).encode()).hexdigest()
sys.exit(0 if h==s['state_sha256'] else 1)" && ok "state.json matches Render's digest" || bad "state.json digest differs from Render's"
  # 4. sync acknowledgement moved since the previous final sync (so Render's last real batch is confirmed)
  ack=$(cat "$app/data/sync_ack.txt" 2>/dev/null)
  [ -n "$ack" ] && ok "sync_ack $ack" || bad "no sync_ack.txt"
  if [ -f "$keep/ack.prev" ]; then
    [ "$ack" != "$(cat "$keep/ack.prev")" ] && ok "acknowledgement advanced since the previous final sync" || bad "acknowledgement did not advance"
  else
    echo "note first final sync recorded; run pre again after the second one"
  fi
  echo "$ack" > "$keep/ack.prev"
  # 5. a verified backup on Oracle holding this exact state
  systemctl start kapp-backup || bad "backup run"
  latest=$(ls -d /var/backups/kapp/20* 2>/dev/null | sort | tail -1)
  if [ -n "$latest" ] && (cd "$latest" && sha256sum -c --quiet SHA256SUMS); then
    tar -xzf "$latest/kalshi.tgz" -C /tmp kalshi/app/data/state.json 2>/dev/null \
      && cmp -s /tmp/kalshi/app/data/state.json "$app/data/state.json" && ok "backup $latest verified and holds this state" \
      || bad "backup does not hold the current state.json"
    rm -rf /tmp/kalshi
  else bad "no verified backup"; fi
  cp "$snap" "$keep/render-final-snapshot.json"
  ;;
post)
  # Oracle's own first sync (practice mode, new key) against Render's final snapshot
  asK git -C "$app" pull -q --ff-only
  ref=$keep/render-final-snapshot.json; now=$app/data/engine_snapshot.json
  [ -s "$ref" ] || { bad "no saved Render snapshot (run pre first)"; exit 1; }
  py "import json,sys; a=json.load(open('$ref')); b=json.load(open('$now'))
ok=True
if b.get('host')!='oracle-kapp-main' or 'error' in b: print('FAIL newest snapshot is not a clean Oracle one:', b.get('host'), b.get('error','')); sys.exit(1)
pa={t:q for t,q in a.get('positions',[])}; pb={t:q for t,q in b.get('positions',[])}
gone=sorted(set(pa)-set(pb)); new=sorted(set(pb)-set(pa)); changed=sorted(t for t in pa if t in pb and pa[t]!=pb[t])
print('positions render', len(pa), 'oracle', len(pb), '| closed since (settled?)', gone, '| new', new, '| size changed', changed)
if new or changed: print('FAIL positions appeared or changed while no machine could trade'); ok=False
extra=sorted(set(b.get('resting_orders',[]))-set(a.get('resting_orders',[])))
if extra: print('FAIL resting orders Render did not have:', extra); ok=False
if a.get('peak_equity_c')!=b.get('peak_equity_c'): print('FAIL peak equity', a.get('peak_equity_c'), b.get('peak_equity_c')); ok=False
lost=sorted(set(a.get('engine_ticker_names',[]))-set(b.get('engine_ticker_names',[])))
if lost: print('FAIL managed tickers lost:', lost); ok=False
if 'engine_ticker_names' not in a or 'engine_ticker_names' not in b: print('FAIL snapshot without ticker names'); ok=False
if b.get('lease_held') is not True: print('FAIL Oracle does not hold the lease'); ok=False
sys.exit(0 if ok else 1)" && ok "Oracle sees the same account and state" || bad "account or state differs"
  [ -n "$(sed -n '/^[[:space:]]*$/!p' "$app/data/lease.json" | grep -o 'oracle-kapp-main')" ] && ok "lease names oracle-kapp-main" || bad "lease does not name oracle-kapp-main"
  echo "note closed positions above must match settlements on Kalshi; anything else is a FAIL"
  ;;
*) echo "usage: sudo kalshi-cutover-verify.sh pre|post"; exit 2;;
esac
[ $fails -eq 0 ] && { echo "ALL CHECKS PASSED"; exit 0; } || { echo "$fails CHECK(S) FAILED: stop the cutover"; exit 1; }
