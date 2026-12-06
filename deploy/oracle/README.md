# Kapp server setup (Oracle, kapp-main)

Kalshi only for now (BOTS="kalshi" in config/settings.env). Alpaca stays on its own VM and is not
installed here; the alpaca pieces stay in the package for a later move. Production stays on Render
until the cutover. Everything is done from Oracle Cloud Shell in the browser; nothing on Joan's PC.

## 1. The VM (created Dec 5 2026)
| Setting | Value |
|---|---|
| Name | kapp-main, public IP 150.136.192.0 |
| Region / AD | US East (Ashburn, the home region), AD-3 |
| Shape | VM.Standard.E2.1.Micro (Always Free, x86_64): 1/8 OCPU, about 950 MB RAM. A1 Arm had no capacity in any AD on Dec 5; move to A1 later if wanted |
| Image | Canonical Ubuntu 24.04 |
| Boot volume | **100 GB** |
| Network | existing VCN and public subnet 10.0.0.0/24 (shared with alpaca-bot), public IPv4 |
| SSH key | made in Cloud Shell (`~/.ssh/kapp-main`, RSA 4096: Cloud Shell is in FIPS mode, no ed25519); never leaves Oracle |

**Storage check:** 47 GB (alpaca-bot boot) + 100 GB (kapp-main boot) = **147 GB of 200 GB**.
**Free Micro slots:** 2 of 2 used (alpaca-bot, kapp-main).

**Access:** Cloud Shell > OCI Bastion (free) > kapp-main. `cloudshell/kapp-ssh.sh` creates the bastion once and
opens a 3 hour port forwarding session; each command makes its own connection through it (ProxyCommand). After `01-harden.sh` the VM's firewall accepts SSH only from 10.0.0.0/24
(the subnet, where the bastion's private endpoint sits), so direct SSH from the internet is refused.
**The subnet's security list is shared with alpaca-bot and is not changed**; the VM firewall is the lock.

## 2. Get this package onto the VM and run it (in Cloud Shell)
```
git clone -q https://github.com/joanchillon/kalshi-longshot-bot.git ~/kalshi-src   # public repo, read only
cp ~/kalshi-src/deploy/oracle/cloudshell/kapp-ssh.sh ~/ && chmod +x ~/kapp-ssh.sh
~/kapp-ssh.sh true                                        # first time: creates the bastion (about 5 min)
~/kapp-ssh.sh --scp ~/kalshi-src/deploy/oracle kapp:oracle-setup
~/kapp-ssh.sh                                             # now on kapp-main, through the bastion
cd ~/oracle-setup && chmod +x *.sh bin/*.sh cloudshell/*.sh
sudo ./01-harden.sh      # refuses to run unless connected through the bastion; then SSH only from 10.0.0.0/24
sudo ./02-users.sh       # kalshi user, folders, venv, secret file (DRY_RUN=true), deploy key; prints the public key
#   add the printed key to github.com/joanchillon/kalshi-longshot-bot > Settings > Deploy keys, "Allow write access" on
sudo ./02-users.sh       # second run clones the repo with that key and installs requirements
sudo ./03-install.sh     # slices, services, timers (monitoring, backups, outbox, Sunday reboot window on; bots off)
sudo kapp-check.sh       # read-only report
```
Then TESTING.md, then CUTOVER.md.

### Secrets on the VM (typed on the VM through Cloud Shell; never in chat, a repo or a log)
`sudo nano /etc/kapp/kalshi.env` (640 root:kalshi). Final production contents, by name:
```
DRY_RUN=true                                  # false only at CUTOVER step C9, with Joan's approval
ENGINE_HOST_ID=oracle-kapp-main
K_API_KEY_ID=<new Oracle-only key id>         # created at CUTOVER C6, not before
K_PRIVATE_KEY_FILE=/etc/kapp/kalshi-key.pem
RUN_TOKEN=<new random value>                  # e.g. output of: openssl rand -hex 32
ODDS_API_KEY=<same value as in Render's environment>
```
The private key goes in its own file, not in kalshi.env (a multi-line key does not fit an env file):
`sudo install -m 640 -o root -g kalshi /dev/null /etc/kapp/kalshi-key.pem && sudo nano /etc/kapp/kalshi-key.pem`
(paste the whole PEM, BEGIN to END lines). Demo testing uses the same two files with the demo key.
Alerts: `sudo nano /etc/kapp/alerts.env`, ALERT_GH_TOKEN = a fine-grained token for this repo with Issues read/write only.

### Outside heartbeat (K2: alert when syncs stop)
After every sync that reaches GitHub, `kalshi-sync.sh` pings a private healthchecks.io URL. If no ping arrives for
90 min (check period 30 min, grace 60 min, set on healthchecks.io), healthchecks.io alerts Joan. That covers a dead VM,
a hung engine and pushes that keep failing. GitHub's own schedules hardly ever fire in this repo, so this check lives
outside GitHub. The URL is a secret (whoever has it can fake pings): it lives only in `/etc/kapp/heartbeat.env`
(600 root:root; systemd reads it as root for `kalshi-sync.service` through the drop-in
`systemd-dropins/kalshi-sync.service.d/heartbeat.conf`). With no file, there is no ping and the sync runs as before.

One-time setup on the VM, right after a sync commit (no engine restart; the sync is a oneshot and the next run picks it up):
```
sudo install -m 755 /srv/kalshi/app/deploy/oracle/bin/kalshi-sync.sh /usr/local/bin/
sudo install -D -m 644 /srv/kalshi/app/deploy/oracle/systemd-dropins/kalshi-sync.service.d/heartbeat.conf \
     /etc/systemd/system/kalshi-sync.service.d/heartbeat.conf
sudo install -m 600 -o root -g root /dev/null /etc/kapp/heartbeat.env
read -rsp "healthchecks.io ping URL (hidden): " u; echo; [[ $u == https://hc-ping.com/* ]] && echo "HC_PING_URL=$u" | sudo tee /etc/kapp/heartbeat.env >/dev/null && echo saved || echo "not a hc-ping.com URL; nothing saved"; unset u
sudo systemctl daemon-reload
systemctl cat kalshi-sync.service | grep heartbeat.env     # the drop-in is loaded
```
Then wait for the next sync and check that healthchecks.io shows the ping. To pause alerts during planned work
(a cutover, a long maintenance), pause the check on healthchecks.io first. A second, read-only check of the repo
(last `engine run` commit, engine snapshot host, lease and age) is `python tools/deadman_check.py`, also runnable
by hand from the Actions tab (`deadman.yml`).

## 3. Separation
Alpaca column: for a later move only; not installed now.

| | kalshi | alpaca |
|---|---|---|
| Linux user | kalshi (no shell, no password) | alpaca (no shell, no password) |
| Home | /srv/kalshi (750) | /srv/alpaca (750) |
| Python | /srv/kalshi/venv | /srv/alpaca/venv |
| Secrets | /etc/kapp/kalshi.env (640 root:kalshi) | /etc/kapp/alpaca.env (640 root:alpaca) |
| Repo access | own deploy key, own repo only | own deploy key, own repo only |
| Service | kalshi-engine (+ sync timer, backtests) | alpaca-engine (installed, off) |
| Sandbox | writes only /srv/kalshi | writes only /srv/alpaca |

Only `ubuntu` can SSH in; it runs bot commands with `sudo -u kalshi ...`. Secret files are filled by Joan over SSH with `sudo nano /etc/kapp/kalshi.env`; never in a repo, a log or a chat.

## 4. Memory on the Micro (about 950 MB)
- **No backtests on this VM** (BACKTEST_ON_VM=no): their units are not installed; backtests keep running on GitHub Actions.
- **Engine + sync cap:** kapp-live.slice MemoryLow 200 MB (best effort), kalshi-engine MemoryMax 600 MB of RAM. Past the cap
  the engine pages to the 2 GB swap file and slows down; it is not killed for it.
- **Not measured yet:** TESTING.md T2 records the engine's real peak on this VM; raise or lower the caps from that.
- Idle Ubuntu on this VM: about 246 MB used, 705 MB available (measured Dec 5 2026).
- The old A1 layout (backtest slice, 5 GB cap) is still in the files for a later move to A1.

## 5. Restart, monitoring, backups
- Both engines: Restart=always (Kalshi after 30 s, Alpaca after 60 s), at most 10 starts an hour; on the limit systemd stops and the alert fires.
- Every important unit has OnFailure=kapp-alert: kalshi-engine, alpaca-engine, kalshi-sync, kalshi-backtest, kapp-health, kapp-backup, kapp-outbox, kapp-reboot.
- kapp-alert writes a journal line at priority err and /var/log/kapp-alerts.log, and opens a GitHub issue (emails Joan) if /etc/kapp/alerts.env has an Issues-only token. If posting fails, the alert unit fails and logs "FAILED to post alert" (no alert loops).
- Bots never hold the alert token: they drop messages in /var/spool/kapp/<bot>; a root unit posts them.
- Health every 5 min: enabled services running, restart limit hit, failed sync/backup/backtest/outbox runs, available memory under 8% of RAM (at least 100 MB), swap over 50%, disk over 80%, last backup older than 36 h.
- Backups daily 11:10 UTC: each run built in a hidden folder (archives + SHA256SUMS, verified) and published by one rename, so a visible backup folder is always complete; of Kalshi's runtime data and repo data, Alpaca's data; 7 days kept; no secrets. Off machine: each bot's private repo (every sync) and manual boot volume backups.
- Security updates install daily; automatic reboots are off. kapp-reboot.timer reboots only Sundays 12:30 UTC and only if an update requires it.

## 6. Starting Kalshi
See TESTING.md (demo key, practice mode) and CUTOVER.md (production).

## 7. Rebuild procedure (reclaim, corruption or a bad change)
1. Create a new VM with section 1's settings in Cloud Shell (or restore the last boot volume backup).
2. Run 01, 02, 03 (about 15 min). Add the new deploy keys to the repos (old ones deleted).
3. Clone each bot's code and data from its private repo; Joan refills /etc/kapp/*.env.
4. Start each bot in DRY_RUN, check one scan, then follow the cutover checklist to go live.
5. While rebuilding, Render remains the production fallback.
Test: do this once on a throwaway VM before cutover and time it.

## 8. Known risks
- **Lease source:** without LEASE_FILE the engine reads data/lease.json from the public raw.githubusercontent.com URL, so making the repo private would block every order (fail closed). K19: set `LEASE_FILE=/srv/kalshi/app/data/lease.json` in /etc/kapp/kalshi.env (the copy the sync pulls every 30 min) and restart the engine right after an "engine run" sync; `sudo kapp-check.sh` then shows the path, the owner and the file's age. Trade-off: a lease change (including owner none as an emergency stop) then reaches the engine at the next sync, up to 30 min, instead of about 1 min; to stop at once use PAUSED.flag on the server or `systemctl stop kalshi-engine`.
- **Idle reclaim:** Oracle may reclaim an idle Always Free instance (7 days with CPU p95, network and memory all under 20%). Backtests are network bound and won't reliably prevent it. Oracle's resource page does not say a paid account changes this; accepted for now, covered by section 7 and Render.
- **Trial end (about Jan 1 2027):** kapp-main is an Always Free Micro, so nothing changes at trial end.
- **Not run on this VM yet:** dependency wheels exist for x86_64 and aarch64; TESTING.md T1 and T2 are the first real run.
- **Location:** the VM is in Virginia; Kalshi sports contracts are available there (checked Dec 4 2026). If Virginia is ever geofenced, sports picks would stop; that would be a reason to move the VM, never to route around it.
- **Location refusals:** a 403 from Kalshi on a new order (its location or region check) writes data/LOCATION_BLOCKED.flag and logs LOCATION_BLOCK, which the next sync emails. New orders stop until a person checks the account on Kalshi and deletes the flag (on the server: `sudo -u kalshi rm /srv/kalshi/app/data/LOCATION_BLOCKED.flag`; the next sync commits the deletion and the engine resumes). Monitoring, settlements, cancels and reduce only orders keep running. Only 403s that look like location refusals block (location words, or Kalshi's sentence style code, or an unreadable answer); another 403 code logs ORDER_FORBIDDEN and skips that market for a day (3 such markets in a day block like a location refusal). A timeout, 408 or 5xx on a new order logs ORDER_UNCERTAIN: the order is never resent and that market is treated as held until any order Kalshi may have created has expired (35 min). For an alert without waiting for the sync, the engine can also drop a file into KAPP_ALERT_OUTBOX; that needs the engine unit to allow writing to /var/spool/kapp/kalshi (not enabled).
- **Engine rows between syncs (ENGINE_PERSIST):** by default server.py keeps its rows in a private temp folder, so a restart loses everything logged since the last sync, and the restore after a restart reads the public repo (which stops working if the repo goes private). With `ENGINE_PERSIST=1` the engine keeps rows, state and the unconfirmed batch in ENGINE_DATA_DIR (/srv/kalshi/data, which the unit already sets and the daily backup already archives) and restores from this machine's repo copy (/srv/kalshi/app/data). PAUSED.flag and LOCATION_BLOCKED.flag are then reconciled with the repo: a flag the repo acknowledged and later deleted is cleared at the next sync or at a restart, and a flag set here that the repo has not acknowledged yet is never cleared. ENGINE_DATA_DIR must be outside the repo checkout (the server refuses to start otherwise). **Enabled on kapp-main since Dec 6 2026, 18:33 UTC** (drop-in, with Joan's approval). How it was enabled: `sudo systemctl edit kalshi-engine`, add `[Service]` and `Environment=ENGINE_PERSIST=1`, save, then `sudo systemctl restart kalshi-engine` right after an "engine run" sync. To undo: remove that line the same way and restart. The lease is a separate step: it is still read from the public URL unless LEASE_FILE is set (see "Lease source" above).
- **No artificial load:** nothing here generates load to avoid idle reclamation; the Alpaca unit sets NO_KEEP_BUSY=1 for when Alpaca moves. The documented Always Free reclaim risk is accepted and covered by the rebuild procedure and Render. The existing Alpaca VM is not changed.
