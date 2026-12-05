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
`KAPP_API_BASE=https://demo-api.kalshi.co`, `KAPP_WS_URL=wss://demo-api.kalshi.co/trade-api/ws/v2`, `K_API_KEY_ID=<demo key id>`, `DRY_RUN=false`, `RUN_TOKEN=<random>`, `ENGINE_HOST_ID=oracle-kapp-main`, `LEASE_FILE=/srv/kalshi/cache/lease-test.json`; the demo PEM in /etc/kapp/kalshi-key.pem.

**Production is paused.** At start the engine restores data/PAUSED.flag and state.json from GitHub, so the demo
engine also runs paused: it records equity and settlements and places no new orders. That is what production
will do on Oracle, so it is the main thing to check. Order placement on demo (steps 2 and 3) can only be seen
if Joan places a resting order on demo.kalshi.co by hand: the pause must cancel it within one scan (log
"paused: no new entries"). The lease gate itself is covered by tests/test_lease.py in T2.
0. Refuse to start: temporarily remove ENGINE_HOST_ID, `sudo systemctl start kalshi-engine`. Pass: the unit fails with "refusing to start live" and an alert fires. Put it back.
1. Lease missing: `sudo systemctl start kalshi-engine`, wait one scan (3 min). Pass: log shows "production lease not held", no demo orders exist.
2. Paused monitoring: `sudo journalctl -u kalshi-engine -n 50`. Pass: "Paused: no new entries", an equity line each scan, no tracebacks.
3. Pause cancel: Joan places one small resting buy order by hand on demo.kalshi.co. Pass: within one scan it is cancelled and the log shows "paused: no new entries". The cancel is allowed with or without the lease.
4. Restart and recovery: `sudo systemctl kill -s KILL kalshi-engine`. Pass: back up in about 30 s, state restored (same engine_tickers), no duplicate orders.
5. Reboot: `sudo reboot`. Pass: engine running again, health timer running.
6. Restart limit: temporarily set a wrong ExecStart in a drop-in, start, wait. Pass: unit reaches start-limit-hit, kapp-alert fires (journal err line, issue if token set). Remove the drop-in.

## T4. Sync and state (20 min, demo engine still running)
- A test branch: `sudo -u kalshi git -C /srv/kalshi/app checkout -b oracle-test && sudo -u kalshi git -C /srv/kalshi/app push -q -u origin oracle-test` (the sync pulls before pushing, so the branch must exist on GitHub)
- `sudo systemctl start kalshi-sync` twice. Pass: data commit pushed to oracle-test; sync_ack.txt changes each time; no duplicate rows in engine_log.csv.
- Kill the engine between two syncs, restart, sync again. Pass: pending rows resent once (the resent flag), no duplicates.
- Switch back: `sudo -u kalshi git -C /srv/kalshi/app checkout main`, delete the branch on GitHub after review.
- After T3 and T4: remove KAPP_API_BASE, KAPP_WS_URL and LEASE_FILE from kalshi.env, set DRY_RUN=true, empty K_API_KEY_ID and the key file, `sudo systemctl stop kalshi-engine`. kapp-check.sh must show "trading key: none" and no demo settings.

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
