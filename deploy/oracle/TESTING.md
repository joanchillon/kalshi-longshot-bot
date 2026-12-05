# Tests on the Oracle VM before cutover (about 2 to 3 hours, all with DRY_RUN=true and no production key)

Each test lists the command and what must be true. Paste outputs back for review. Stop at the first failure.

## T1. Setup is what we think (5 min)
`sudo kapp-check.sh`
- aarch64, Ubuntu 24.04, Python 3.12; SSH: passwordauthentication no, permitrootlogin no, allowusers ubuntu
- IPv4 INPUT: lo, established, icmp, tcp 22 only from ADMIN_IPV4, then reject; IPv6 INPUT: no tcp 22 rule at all
- reboot policy: Automatic-Reboot "false"; kapp-reboot.timer next run is a Sunday 12:30 UTC
- both bots: DRY_RUN=true, trading key: none; services OnFailure=kapp-alert@...; StartLimitBurst=10
- backtest slice: MemoryMax 5G, CPUQuota 1s per second (100%)

## T2. Real ARM install and tests (15 min)
```
sudo -u kalshi bash -c 'cd /srv/kalshi/app && /srv/kalshi/venv/bin/pip install -r requirements.txt && for t in tests/test_*.py; do /srv/kalshi/venv/bin/python $t >/dev/null || echo FAIL $t; done; echo tests done'
sudo -u kalshi /srv/kalshi/venv/bin/python -c "import cryptography, websocket, requests; from cryptography.hazmat.primitives.asymmetric import rsa; rsa.generate_private_key(public_exponent=65537, key_size=2048); print('crypto ok')"
```
Pass: no FAIL lines, "crypto ok".

## T3. Engine against Kalshi DEMO (30 min)
Joan makes a demo account at demo.kalshi.co and a demo API key (never the production one), and puts in /etc/kapp/kalshi.env:
`KAPP_API_BASE=https://demo-api.kalshi.co`, `KAPP_WS_URL=wss://demo-api.kalshi.co/trade-api/ws/v2`, the demo key id and key, `DRY_RUN=false`, `RUN_TOKEN=<random>`, `ENGINE_HOST_ID=oracle-kapp-main`, `LEASE_FILE=/srv/kalshi/cache/lease-test.json`.
0. Refuse to start: temporarily remove ENGINE_HOST_ID, `sudo systemctl start kalshi-engine`. Pass: the unit fails with "refusing to start live" and an alert fires. Put it back.
1. Lease missing: `sudo systemctl start kalshi-engine`, wait one scan (3 min). Pass: log shows "production lease not held", no demo orders exist.
2. Lease to this host: `echo '{"owner":"oracle-kapp-main"}' | sudo -u kalshi tee /srv/kalshi/cache/lease-test.json`. Pass: demo orders appear on demo.kalshi.co within 2 scans.
3. Lease to "render": same file with owner render. Pass: no new orders after 60 s; resting orders can still be cancelled (guard log shows cancels).
4. Restart and recovery: `sudo systemctl kill -s KILL kalshi-engine`. Pass: back up in about 30 s, state restored (same engine_tickers), no duplicate orders.
5. Reboot: `sudo reboot`. Pass: engine running again, health timer running.
6. Restart limit: temporarily set a wrong ExecStart in a drop-in, start, wait. Pass: unit reaches start-limit-hit, kapp-alert fires (journal err line, issue if token set). Remove the drop-in.

## T4. Sync and state (20 min, demo engine still running)
- A test branch: `sudo -u kalshi git -C /srv/kalshi/app checkout -b oracle-test`
- `sudo systemctl start kalshi-sync` twice. Pass: data commit pushed to oracle-test; sync_ack.txt changes each time; no duplicate rows in engine_log.csv.
- Kill the engine between two syncs, restart, sync again. Pass: pending rows resent once (the resent flag), no duplicates.
- Switch back: `git checkout main`, delete the branch on GitHub after review.

## T5. Alerts (10 min)
For each of kalshi-engine, kalshi-sync, kapp-backup, kapp-health, kapp-outbox, kapp-reboot:
`sudo systemctl start kapp-alert@<unit>.service` and `systemctl show <unit> -p OnFailure`.
Pass: OnFailure names kapp-alert for every unit; a journal err line per alert (`journalctl -t kapp-alert -p err`); a GitHub issue if alerts.env has the token.
Real failure: a drop-in `ExecStart=/bin/false` on kapp-backup, start it. Pass: alert fires. Remove the drop-in.
Alert failure visibility: put a wrong token in alerts.env, trigger one alert. Pass: kapp-alert@ unit failed + "FAILED to post alert" in the journal. Restore the token.

## T6. Backups and restore (15 min)
`sudo systemctl start kapp-backup && sudo kapp-check.sh | sed -n '/== backups/,/== alerts/p'`
Pass: a /var/backups/kapp/<stamp>/ folder with kalshi.tgz and SHA256SUMS, `sha256sum -c` OK.
Interrupted backup: `sudo timeout -s KILL 0.3 /usr/local/bin/kapp-backup.sh`. Pass: only a .tmp-<stamp> folder from that run, no new visible folder; kapp-check shows the latest complete one.
Missing backup alert: `sudo mv /var/backups/kapp /var/backups/kapp.off && sudo touch -d '3 days ago' /var/lib/kapp/installed && sudo systemctl start kapp-health`. Pass: "no backup exists" alert. Undo both.
Broken checksum alert: append a byte to the latest kalshi.tgz copy in a test folder named 20990101T000000Z, run kapp-health. Pass: "fails it" alert. Remove the test folder.
Restore drill: extract the latest kalshi.tgz into /tmp/restore and diff state.json and sync_ack.txt against the live files. Pass: identical.

## T7. Resource limits (30 min)
- One backtest run while the demo engine runs: `sudo systemctl start --no-block kalshi-backtest`, stop it after 20 min with `sudo systemctl stop kalshi-backtest`.
  Record peak MemoryCurrent of kapp-backtest.slice and of kalshi-engine. Pass: engine scans stay on time (log every 3 min).
- Memory pressure: `sudo systemd-run -p Slice=kapp-backtest.slice --wait python3 -c "a=[bytearray(1<<20) for _ in range(8000)]"` (asks for 8 GB). Pass: that process is OOM-killed inside the slice (memory.events oom_kill > 0), kalshi-engine stays active with NRestarts unchanged.
- CPU: same with `stress-ng --cpu 2 -t 120s` in the slice. Pass: slice capped near 1 core, engine scan times unchanged.
- Only one backtest at a time: start kalshi-backtest twice. Pass: second start exits at once (flock).
Parallel shards stay off until these numbers are reviewed.

## T8. Reboot window
`systemctl list-timers kapp-reboot.timer` shows the next Sunday 12:30 UTC; `grep Automatic-Reboot /etc/apt/apt.conf.d/*` shows "false".
