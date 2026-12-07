# Kalshi production cutover: Render to Oracle (accelerated plan)

No multi-week parallel period. The safety comes from three layers, not from waiting:
1. **One key:** Render's Kalshi key is deleted before Oracle gets a new one. A deleted key can't trade anywhere.
2. **Lease (always on in the code):** each machine sends orders only if data/lease.json names its ENGINE_HOST_ID; unclear means no orders; a live engine without a valid ENGINE_HOST_ID refuses to start.
3. **Practice mode:** Render is set to DRY_RUN=true and suspended; Oracle starts with DRY_RUN=true until checked.

## How the lease changes, and why it never restarts Render
- The lease is the file data/lease.json on main. "Nobody" is `{"owner": "none"}`; Oracle is `{"owner": "oracle-kapp-main"}`. Each change is one small commit to that file on main (by me or Joan, from GitHub's web editor or git).
- Render auto-deploys main, but its build filter ignores `data/**` and `**/*.md` (checked in Render's service settings, Dec 4 2026), the same reason the 30-minute data syncs never restart it. So a lease commit does NOT redeploy or restart Render, and its unsynced rows stay in memory until the next sync.
- Never commit a lease change together with code (any .py or .github change restarts Render). Check the commit touches only data/lease.json.
- Without LEASE_FILE an engine reads the lease from the public raw.githubusercontent.com URL; with the repo private those reads fail and every order is blocked (fail closed). Oracle reads it from its own synced copy via LEASE_FILE since Dec 6 2026 (K19), so a lease change reaches it at the next sync (up to 30 min). Render has no LEASE_FILE: with the repo private it can never hold the lease, and the Render rollback below (R1-R5) would need it added first.

## Before cutover (must be done)
| # | What | Who | Time |
|---|---|---|---|
| 1 | Approve this package; create the VM (README section 1) | Joan | 15 min |
| 2 | Copy the ZIP to the VM, run 01, 02, add the 2 deploy keys, run 02 again, run 03 | Joan (I read outputs) | 30 min |
| 3 | Kalshi code changes reviewed and merged to main: lease gate, demo endpoint setting, sync snapshot, lease.json (branch `oracle-migration`, see kalshi-oracle-migration.diff) | me, Joan approves | ready |
| 4 | Render env ENGINE_HOST_ID=render set FIRST (Render restarts once, right after a sync), then the branch is merged (second restart): without the host name a live engine now refuses to start. Next scans trade normally; the sync snapshot shows host render, lease_held true | me via Render dashboard, Joan approves | 15 min |
| 5 | TESTING.md T1 to T8 pass on the VM with the demo key | Joan + me | 2 to 3 h |
| 6 | Demo rehearsal of steps C1 to C9 and rollback R1 to R6 below | Joan + me | 45 min |
| 7 | Alerts token in /etc/kapp/alerts.env; RUN_TOKEN (new random) in /etc/kapp/kalshi.env | Joan | 5 min |

Nothing else needs to wait. Shortest realistic timeline: VM and tests on day 1, rehearsal and cutover on day 2 in a quiet hour (3 to 5 am Pacific, few games live). One real constraint: the demo rehearsal needs a demo account, which Joan creates himself.

## What carries over and how it's checked
| Item | Where it lives | Check after cutover |
|---|---|---|
| Open positions | Kalshi account (not the key) | Oracle's first scan lists the same positions as Render's last equity row |
| Resting orders | Kalshi account. While paused, buy orders are cancelled every scan; only position reducing orders can rest | Oracle's snapshot lists the same resting orders (none expected while paused) |
| Pending settlements, fills, picks | data/*.csv in the repo, pushed by the final Render sync | row counts equal before and after |
| Engine state (peak equity, our tickers, add-ons, open orders) | data/state.json, restored at Oracle start | same peak_equity_c and engine_tickers count |
| Sync acknowledgement | data/sync_ack.txt; Render's last real batch confirmed by the second final sync | sync_ack.txt changed between the two final syncs |
| Strategy configuration | code (rules.py, engine.py), same commit | Oracle runs the same commit as Render (`git log -1`) |
| Paused rules (middles, band), test-mode tails | rules.py flags | same scan_log decisions |

## Cutover sequence (target: under 15 minutes without new orders; positions are never left unmanaged for longer)
Render is never restarted during cutover (a restart wipes its unsynced rows), so orders are stopped with the lease, not with DRY_RUN.
C1. **Stop orders on Render:** commit data/lease.json with owner "none" on main. Render keeps its last lease answer for up to 60 s, and GitHub may serve the old file for up to 5 min.
C2. **Wait out the caches, then prove Render can't submit:** wait at least 6 minutes after the C1 commit. Then run bot.yml once: Render's snapshot (data/engine_snapshot.json) must show `"lease_held": false`, read fresh (force) at that sync. Also no new orders on Kalshi for 2 scans, and Render's log shows "production lease not held" if it tried. If lease_held is still true, wait and repeat; never continue while it is true. Resting orders keep their 30 min expiry.
C3. **Final sync:** run bot.yml by hand twice. The second run confirms the first batch (sync_ack.txt changes); anything still pending after that was made after C1, so it holds no orders. Record the last equity row, positions and state.json.
C3b. **Verify before suspending:** on Oracle run `sudo kalshi-cutover-verify.sh pre` after EACH of the two syncs. It checks: Oracle's repo copy equals GitHub main; the final snapshot is fresh and the exchange answered (open positions, resting orders and the sorted managed tickers recorded); Render reports lease_held false; state.json matches the digest Render reported; the sync acknowledgement advanced between the two syncs; a verified Oracle backup holds that exact state. **Any FAIL: stop here.** Render keeps running with the lease set to "none"; to resume normal trading set the lease back to "render".
C4. **Suspend Render** (dashboard: Suspend) and disable bot.yml (`gh workflow disable bot.yml`), so the outside timer can't start it. Render stays available for rollback.
C5. **Revoke:** Joan deletes Render's API key in Kalshi. From now on no copy of the old key works.
C6. **New key:** Joan creates a new production key and puts it only on Oracle (SSH, never in chat): key id as K_API_KEY_ID in /etc/kapp/kalshi.env, the PEM in /etc/kapp/kalshi-key.pem (README "Secrets on the VM"). The demo settings must already be gone (KAPP_API_BASE, KAPP_WS_URL, and a LEASE_FILE that points at a demo lease); keep ENGINE_HOST_ID=oracle-kapp-main and DRY_RUN=true. Since K19 the production LEASE_FILE=/srv/kalshi/app/data/lease.json is allowed (README "Lease source").
C7. **Lease:** only after C2 proved Render can't submit and C4 suspended it: commit data/lease.json with owner oracle-kapp-main on main.
C8. **Start Oracle in practice mode:** `sudo systemctl start kalshi-engine`, wait one scan, `sudo systemctl start kalshi-sync`, then `sudo kalshi-cutover-verify.sh post`: Oracle's own snapshot must show the same positions (only settled ones may be gone), no unknown resting orders, the same peak equity, every managed ticker name still present, and lease_held true (wait up to 6 min for the caches after C7). **Any FAIL: rollback (R1 to R6).**
C9. **Go live (only with Joan's explicit approval):** DRY_RUN=false in /etc/kapp/kalshi.env, `sudo systemctl restart kalshi-engine`, `sudo systemctl enable --now kalshi-sync.timer kalshi-engine`. While data/PAUSED.flag exists, "live" means live monitoring only: no new entries, resting buy orders cancelled, equity and settlements recorded. Watch 2 hours: an equity row every scan, syncs every 30 min, alerts quiet. New entries start only when Joan removes PAUSED.flag, a separate decision.

At no point can both send orders: from C1 the lease names neither, from C4 Render isn't running, from C5 its key is dead, and the lease names Oracle only from C7. Oracle has no production key before C6 and stays in practice mode until C9.

## Rollback (about 10 minutes)

**Retired (Dec 7 2026).** `bot.yml` and its Render-era secrets (`BOT_URL`, `RUN_TOKEN`, `KALSHI_API_KEY_ID`, `KALSHI_PRIVATE_KEY`) are removed, and with the repo private Render could not read the lease anyway. Render stays suspended. If Oracle is lost, rebuild it (README section 7) instead. The steps below are kept as history only.
R1. Oracle: `sudo systemctl disable --now kalshi-engine kalshi-sync.timer`, then a final `sudo systemctl start kalshi-sync` to save its rows.
R2. Joan deletes the Oracle key in Kalshi.
R3. Lease to "render" on main.
R4. Joan creates a new key and puts it in Render's environment (Render keeps DRY_RUN=false); Resume the service.
R5. Re-enable bot.yml and the outside timer.
R6. Check Render's first scan and sync.

## After cutover
- Keep Render suspended (not deleted) for 2 weeks, then decide.
- Repo stays public for now: the Sheet and state restore keep working unchanged. Going private comes later (sheet writer, alert target, see oracle-migration-plan.md).
