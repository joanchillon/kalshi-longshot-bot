# Kapp server setup (Oracle A1) — for review, nothing has been run

One Arm VM for both bots, fully separated. Production stays on Render until the cutover.

## 1. VM to create (Joan, in the console, only after approval)
| Setting | Value |
|---|---|
| Name | kapp-main |
| Region / AD | US East (Ashburn), any AD with capacity |
| Shape | VM.Standard.A1.Flex, **2 OCPU, 12 GB** (Always Free) |
| Image | Canonical Ubuntu 24.04 (aarch64) |
| Boot volume | **100 GB**, in-transit encryption on |
| Network | existing VCN, public subnet, public IPv4; no IPv6 needed |
| SSH key | a key pair Joan makes on his own computer; only the .pub is uploaded |

**Storage check:** 47 GB (alpaca-bot boot) + 100 GB (kapp-main boot) = **147 GB of 200 GB**. Boot volume backups are counted separately (5 included).

**Security list (VCN > subnet > security list), ingress:** keep only TCP 22 with source = Joan's home IP /32. Remove 0.0.0.0/0 on 22 if present. No other ingress. Egress: all (the bots call out to Kalshi, Alpaca, weather and odds APIs, GitHub).

**Boot volume backups:** Block Storage > Boot Volumes > kapp-main > Backup policy: none for now; take a manual backup after setup and before cutover (max 5 kept, rotate).

## 2. Get this package onto the VM and run it
From Joan's computer, in the folder holding the ZIP (replace IP with the VM's public IP):
```
scp kapp-oracle-setup.zip ubuntu@IP:~
ssh ubuntu@IP
python3 -m zipfile -e kapp-oracle-setup.zip ~ && cd ~/oracle-setup && chmod +x *.sh bin/*.sh
nano config/settings.env  # set ADMIN_IPV4 to your home IP (the script refuses to run without it)
sudo ./01-harden.sh      # updates, SSH keys-only, firewall (SSH only from ADMIN_IPV4, no IPv6 SSH), fail2ban, security updates without auto reboot, swap
sudo ./02-users.sh       # users, folders, venvs, empty secret files (DRY_RUN=true), deploy keys; prints the 2 public keys
#   add each printed key to its repo (Settings > Deploy keys): kalshi with write access, alpaca read only
sudo ./02-users.sh       # second run fetches both repos with their own keys (repos come from config/settings.env)
sudo ./03-install.sh     # slices, services, timers (monitoring, backups, outbox, Sunday reboot window on; bots off)
sudo kapp-check.sh       # read-only report: paste it back for review
```
Then TESTING.md, then CUTOVER.md.

## 3. Separation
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

## 4. Live trading protected from backtests (12 GB, 2 cores)
What actually protects the live bots:
- **Hard caps on backtests (the real protection):** kapp-backtest.slice MemoryMax 5 GB (throttled from 4 GB), 512 MB swap, at most 1 core, lowest CPU and IO weight, nice 19. Above 5 GB the kernel kills the backtest inside its slice; it can't take memory from anything else.
- **One backtest at a time:** kalshi-backtest runs the 8 parts one after another under a lock; a second start exits. Parallel parts stay off until the ARM tests (TESTING.md T7) are reviewed.
- **Room left for live:** 12 GB minus the 5 GB cap leaves about 7 GB for the OS and bots, which use about 1.5 GB.
- **OOM ordering:** bots OOMScoreAdjust -500, backtests +900, so if memory still runs out the kernel kills a backtest first.
- **MemoryLow=3G on the live slice is best effort only:** under pressure the kernel reclaims other groups first, but it is not a reservation.
- Tested in TESTING.md T7 (an 8 GB request inside the backtest slice must be killed while the engine keeps scanning).
Measured: one backtest part peaked at 1.5 GB and about 13% of one core.

## 5. Restart, monitoring, backups
- Both engines: Restart=always (Kalshi after 30 s, Alpaca after 60 s), at most 10 starts an hour; on the limit systemd stops and the alert fires.
- Every important unit has OnFailure=kapp-alert: kalshi-engine, alpaca-engine, kalshi-sync, kalshi-backtest, kapp-health, kapp-backup, kapp-outbox, kapp-reboot.
- kapp-alert writes a journal line at priority err and /var/log/kapp-alerts.log, and opens a GitHub issue (emails Joan) if /etc/kapp/alerts.env has an Issues-only token. If posting fails, the alert unit fails and logs "FAILED to post alert" (no alert loops).
- Bots never hold the alert token: they drop messages in /var/spool/kapp/<bot>; a root unit posts them.
- Health every 5 min: enabled services running, restart limit hit, failed sync/backup/backtest/outbox runs, memory under 800 MB, swap over 50%, disk over 80%, last backup older than 36 h.
- Backups daily 11:10 UTC: each run built in a hidden folder (archives + SHA256SUMS, verified) and published by one rename, so a visible backup folder is always complete; of Kalshi's runtime data and repo data, Alpaca's data; 7 days kept; no secrets. Off machine: each bot's private repo (every sync) and manual boot volume backups.
- Security updates install daily; automatic reboots are off. kapp-reboot.timer reboots only Sundays 12:30 UTC and only if an update requires it.

## 6. Starting Kalshi
See TESTING.md (demo key, practice mode) and CUTOVER.md (production).

## 7. Rebuild procedure (reclaim, corruption or a bad change)
1. Create a new VM with section 1's settings (or restore the last boot volume backup).
2. Run 01, 02, 03 (about 15 min). Add the new deploy keys to the repos (old ones deleted).
3. Clone each bot's code and data from its private repo; Joan refills /etc/kapp/*.env.
4. Start each bot in DRY_RUN, check one scan, then follow the cutover checklist to go live.
5. While rebuilding, Render remains the production fallback.
Test: do this once on a throwaway VM before cutover and time it.

## 8. Known risks
- **Lease source:** the engine reads data/lease.json from the public raw.githubusercontent.com URL. Making the repo private would block every order (fail closed) until the lease source changes (LEASE_FILE on Oracle's synced copy, or an authenticated read). See CUTOVER.md.
- **Idle reclaim:** Oracle may reclaim an idle Always Free instance (7 days with CPU p95, network and memory all under 20%). Backtests are network bound and won't reliably prevent it. Oracle's resource page does not say a paid account changes this; accepted for now, covered by section 7 and Render.
- **Trial end (about Jan 1 2027):** stay at 2 OCPU / 12 GB A1 total or all A1 instances are disabled.
- **ARM:** all dependency wheels exist for aarch64, but the code has not run on ARM yet (section 6 is the first real test).
- **Location:** the VM is in Virginia; Kalshi sports contracts are available there (checked Dec 4 2026). If Virginia is ever geofenced, sports picks would stop; that would be a reason to move the VM, never to route around it.
- **No artificial load:** nothing here generates load to avoid idle reclamation; the Alpaca unit sets NO_KEEP_BUSY=1 for when Alpaca moves. The documented Always Free reclaim risk is accepted and covered by the rebuild procedure and Render. The existing Alpaca VM is not changed.
