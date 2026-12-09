# Kalshi longshot bot: notes for Claude

Owner: Joan. He wants very short answers (about 2 sentences), plain words, no dashes in writing, step by step for anything he has to do himself, and to be told when he is wrong.

## What this is

An automated Kalshi betting bot. It buys NO on overpriced longshots (mostly weather) using resting maker orders.

* `engine.py`: scans, picks, places and cancels orders, tracks settlements. Settings live at the top of the file.
* `rules.py`: which market types and price ranges are allowed.
* `edges.py`: per-type checks (weather data, sports odds and so on).
* `server.py`: runs the engine on the server; `remote_run.py` syncs data with GitHub every 30 minutes.
* `backtest.py`: replays history; trade-checked mode uses the real trade tape. Runs on Joan's PC (`D:\Research\kalshi`, no credentials).
* Research results never go into the repo (decision, Dec 6 2026). `backtest.yml` and `analysis.yml` are a backup only: read-only, inputs checked by `tools/research_inputs.py`, results uploaded as an artifact with a `manifest.json` (`tools/run_manifest.py`).
* Data and logs live in `data/`; research scripts in `data/analysis/`, results in `data/research/`.
* Tax records (Dec 2026): `data/fills.csv` has every fill once (buys, stop losses, sales, with fee and maker or taker), and `data/equity_v2.csv` is the balance history with a header (settlements: 14 days, extended up to 90 after a gap). `equity.csv` stays as it is (raw data, never rewritten).

## Production (live, real money)

* Runs on Joan's free Oracle Cloud server **kapp-main** (Ashburn, E2.1.Micro), not on his PC. The services are `kalshi-engine` and `kalshi-sync.timer`; settings are in `/etc/kapp/kalshi.env`.
* Access: Oracle Cloud Shell, then `~/kapp-ssh.sh` (goes through the OCI Bastion). Direct SSH is blocked by design.
* The lease (`data/lease.json`) says which host may trade: `oracle-kapp-main`. Render (`srv-dc6ur5m7bikc738en2k0`) is suspended and kept only as a rollback.
* Live config since Dec 5 2026:
  * Only weather tails are bought (`rules.WEATHER_TAILS_ONLY = True`); add-ons are off.
  * At most 70% of equity can be at risk (`MAX_AT_RISK = 0.70`).
  * K2b (Joan, Dec 7 2026): open picks plus resting orders on markets of one date can lose at most 7.5% of equity (`MAX_PER_SETTLE_DATE = 0.075`, date from the ticker). Checked order by order; an order that would go past it is skipped and logged as `date_cap` (once an hour per ticker). The K7 gate checks the same cap.
  * The 30% drawdown pause is measured from the peak since `DD_PEAK_SINCE` (equity was about $196 then).
  * `DRY_RUN=false`.
  * Weather tails brake (Joan, Dec 6 2026; rules by the Validator): `tails_brake.py`, run by the sync, pauses new entries if one tail loses more than 6% of equity, the tails total falls below -$35, 4+ losses in the first 50 tails, or 9+ in the last 100. Recalibrated by the Validator and approved by Joan on Dec 6 2026, before any trip: b was -$12 (and "below $0" before that), c and d were 3 in 50 and 6 in 100, which watched continuously would have paused by mistake in ~19% and ~67% of normal 3 month runs. It only pauses; resuming is a PR that deletes `data/PAUSED.flag` and sets `ack: true` in `data/tails_brake.json`.
  * Automatic rules in the sync (K-R1, PENDING Joan's approval of each limit): `rules_sync.py` runs the tails brake unchanged plus K-X1 (one ticker first bought since Dec 5 19:45 loses more than 2 x the pick size in force when bought, 6% of the equity then: pause), K-D5 (no settlement for 36 h while markets ended over 36 h ago: warning) and K-F2 (no fill in the last 100 tail orders: warning). Only pauses or warns; state in `data/rules_state.json`, same resume by PR.
* A1 (Joan, Dec 9 2026): with no sync reaching the engine for `SYNC_STALE_MIN` = 70 minutes, a stop sent through the repo can't arrive, so the engine stops opening entries by itself (entries cancelled, no amends, `sync_stale_pause` row, no PAUSED.flag) until the next sync (`sync_stale_clear`). The clock is the last sync seen, kept across restarts (only with `ENGINE_PERSIST=1`, as on Oracle; without it every restart gives another 70 minutes). Only `kalshi-sync.sh` may call `/sync`, right after its pull: a call by hand would restart the clock.
* The server pulls `main` on every sync. Code changes only take effect after `kalshi-engine` restarts.
* Kalshi's API location check expires every 7 days, and Joan re-verifies it himself on the Kalshi API keys page. It cannot be automated: do not fake a location.

## Hard rules

* Never change strategy, risk limits, the lease, `DRY_RUN` or the pause, and never enable new strategies, without Joan's explicit approval of that specific change.
* Push to `main` only right after an "engine run" sync commit, so you don't race the server's data pushes.
* Every new order goes through `submit_order()`: the lease, then the one risk gate (`risk.py`, K7). Never add an order path around it. `risk.ENFORCE` is True (blocks) since Dec 9 2026; changing it is a live change: Joan's approval and a restart.
* Never print, cat, screenshot or paste key files or secrets (`/etc/kapp/kalshi-key.pem`, `/etc/kapp/*.env`). Never ask Joan for passwords, keys or credentials. He enters them himself through hidden prompts (`sudo kapp-set-key.sh` for the Kalshi key).
* Do not touch the separate Alpaca server or project, and do not suspend or resume Render.
* No Oracle billing changes and no payment cards. Do not add artificial load to dodge idle reclamation.
* Do not claim something was tested or verified unless it actually was.

## Tests

`python tests/test_<name>.py` for each file in `tests/` (offline; set `ENGINE_DATA_DIR` to a temp folder). All must pass before any merge.

## Research status (Dec 5 2026, full report in `data/research/strategy_report_2026-12.md`)

* Kalshi prices are well calibrated; taker strategies lose after fees.
* Rejected: sports favorites, Kalshi vs Pinnacle, forecast models, weather middles, the cheap NO band and stop losses.
* Two candidates are waiting for Joan's approval:
  1. A 2 week **shadow test** (log only, no orders) of late near-certain favorites: YES 94 to 98c, 1 to 6h before the end, non-sports, spread 2c or less.
  2. A **split test** of weather tail orders placed 2c cheaper and left up longer.
* Clean backtest files are the `*_trades*` outputs written after Dec 4 2026 (bt-v2 cache). Older files have a bug that dropped losing favorites.
