# Kalshi Longshot Bot

A small bot that bets against longshots on Kalshi. It buys **NO** on markets where YES is priced between about 4¢ and 15¢, using resting limit orders, small bet sizes, and many unrelated markets. Positions are held until the market settles.

**Why this strategy:** research on over 300,000 Kalshi contracts (Bürgi, Deng and Whelan, *Makers and Takers: The Economics of the Kalshi Prediction Market*) found that cheap contracts win less often than their price implies, and that traders who post resting orders (makers) do better than those who take them. The edge is thin and has been shrinking, so treat this as an experiment, not guaranteed income.

> Not financial advice. You can lose the money in your account. Run it in dry run mode first.

## Rules per market type (rules.py)

| Type | YES range | Stop new bets | Longest bet | Notes |
|---|---|---|---|---|
| Weather (daily highs/lows) | 5-20c | 1h before end, and 11am local on the day | 2 days | Forecasts can only veto |
| Financial (S&P, Nasdaq, FX, yields) | 6-20c | 2h before end | 3 days | Polymarket can veto |
| Published prices (gas, diesel) | 6-20c | 4h before end | 8 days | Weekly ones (TSA, weekly gas): 12h |
| Big economic releases (CPI, jobs, Fed, GDP) | skip | | | Efficiently priced; lost money for other bots |
| Sports | 6-20c | 4h before end; 2h before kickoff | 7 days | Books check needs 5c edge, worst of 4 devig methods; only fee free series |
| Crypto and commodities | 6-20c | 1h before end | 3 days | Needs money in Kalshi's crypto pot |
| Politics, mentions, company news, 15 min crypto | skip | | | Insider risk or proven losers |
| Everything else | 6-20c | 4h before end | 7 days | Polymarket can veto |

A market type with 5+ settled bets and a net loss is switched off automatically.

## Alerts and tracking

* **Alerts by email:** a daily loss stop, a drawdown pause, a crash, a stop loss sale, 3+ order errors in one sync, or the server not responding opens a GitHub issue, which GitHub emails to you.
* **Fill quality** (`data/fill_quality.csv`): what each filled bet is worth one hour later. Consistently negative means better informed traders are picking off the orders.
* **Closing line value** (`data/clv.csv`, sports with an odds key): the YES price we sold vs the books' fair price right before the game. Positive on average is the fastest sign of a real sports edge.
* Both appear as one line each in the weekly email (with a verdict once there are 10+ data points).

## How it decides

| Question | Rule |
|---|---|
| Which markets | YES mid price 6¢ to 20¢ (where the longshot bias is strongest; above ~20¢ it disappears), spread 3¢ or less, at least 300 contracts traded in 24h, closes between 12 hours and 7 days from now, no parlay (combo) markets |
| What price | Posts a NO bid 1¢ better than the best current NO bid and never crosses the spread (maker only) |
| Is it worth it | Needs at least 2% profit per win after an estimated fee |
| How much | 6% of account equity per market, always keeps 10% cash |
| Spreading risk | Max 1 position per event and per game (so no two bets on the same match across different markets), max 2 per series, max 6 per Kalshi category, max 5 new orders per run |
| Ranking | Prefers higher return per day until settlement, weighted by trading volume |
| How often | Full scan every 10 minutes, stop loss check every 5 minutes (on Render, running all the time) |
| Unfilled orders | Expire after 9 minutes, so every scan starts from fresh prices |
| Stop loss | If YES on a bet the bot made reaches 50c (the longshot is now the favourite), it sells the NO. Bets you placed yourself are never touched |
| Fresh news | Skips a market if YES jumped 50%+ since yesterday, anything that settles within 4 hours. Sports: never live; with an odds key, same day games are allowed until 2 hours before kickoff, without one same day games are skipped |
| Fees | Each series' real fee type is read from Kalshi. Series where resting orders pay a fee are skipped (the edge is too thin); elsewhere the real fee is used |
| Daily loss limit | No new bets for the rest of the day (US Eastern) after equity drops 15% from the day's first reading |
| Money at risk | Open bets plus resting orders never exceed 60% of equity; bets shrink to fit |
| Insider risk | Skips mentions, political announcements and company news markets |
| Sports | With an `ODDS_API_KEY`, only game winner markets where Kalshi prices the longshot at least 3c above the sportsbooks' fair odds, with the bookmaker's cut removed four ways (multiplicative, additive, power, Shin) and the least favourable result used (Pinnacle's line when available, the sharpest book, otherwise the average of DraftKings, FanDuel and BetMGM) (books updated within the last hour, refreshed hourly on game day) |
| Weather | Daily high and low brackets follow the base longshot rule. Forecasts (NWS with station bias correction, GFS and ECMWF ensembles) can only veto: if any says the range is at least as likely as Kalshi's price, skip. No same day bets after 11am local. Max 2 days ahead. Why: other bots' records show forecast models lose to the market when used as a buy signal |
| Polymarket | For other markets (economics, crypto, culture...), searches Polymarket for the same question. If a confident match (same numbers, similar wording) prices the longshot at least as high as Kalshi, the bet is skipped. No match or Polymarket down never blocks or adds a bet |
| Auto tuning | A series or Kalshi category with 5+ settled bets and a net loss is skipped, and so is a YES price range (6-10c, 11-15c, 16-20c) with 15+ settled bets and a net loss |
| Safety stop | If equity falls 30% below its peak, it stops and creates `PAUSED.flag`. Delete that file to resume |

All of these numbers can be changed in `config.json`.

## Files

```
kalshi_bot.py                  the bot
.github/workflows/bot.yml      hourly schedule on GitHub (free)
server.py, render.yaml         the free Render server (Oregon) that places the bets
remote_run.py                  GitHub's hourly job: wakes Render, runs the bot, saves results
data/                          bot_log.csv and equity.csv, saved after each run
config.example.json            settings template for running it yourself
requirements.txt               Python packages
tests/test_strategy.py         offline test of the decision logic
deploy/kalshi-bot.service      optional: run on your own Linux server
```

## Running it for free, with nothing open on your side

The bot runs all the time on a free Render server in Oregon (GitHub's own servers are in Washington state, where Kalshi blocks sports markets). Every 30 minutes GitHub syncs with it and saves everything it did in `data/`. Neither service needs a card.

**Reliable schedule:** GitHub's own scheduler often doesn't fire on new private repos. So the Render server doesn't wait for it: if no sync arrives within 10 minutes of a restart, it starts by itself using the `DRY_RUN` variable set in Render's Environment (set it to `false` there too). To make the GitHub syncs and the weekly email reliable, trigger them from cron-job.org (below).

**Keep it awake:** Render's free server sleeps after 15 minutes without visitors. Create a free account at cron-job.org and add a job that opens your Render URL every 10 minutes. After any restart the bot waits for GitHub's next hourly sync before trading, up to 30 minutes (or run the workflow by hand).

**Optional: sportsbook check.** Get a free key at the-odds-api.com, then add it in Render (**kalshi-bot > Environment**, name `ODDS_API_KEY`). Without it, sports markets are bet without the check.

**One time setup**

1. **Kalshi API key** (key type **RSA**, scopes read and write): Kalshi > Account & Security > API Keys. Copy the Key ID and open the private key file.
2. **Render:** sign up at render.com with your GitHub account. Click **New > Blueprint**, pick this repo. Render reads `render.yaml` and asks for:
   * `KALSHI_API_KEY_ID`: the Key ID
   * `KALSHI_PRIVATE_KEY`: the whole private key file, including the `BEGIN` and `END` lines
   Click **Deploy**. When it is live, copy the service URL (like `https://kalshi-bot-xxxx.onrender.com`), then open **Environment** and copy the generated `RUN_TOKEN`.
3. **GitHub secrets:** repo **Settings > Secrets and variables > Actions > Secrets**, add `BOT_URL` (the Render URL) and `RUN_TOKEN` (the token from Render).
4. **Dry run or live:** repo **Settings > Secrets and variables > Actions > Variables**, `DRY_RUN` = `true` (only logs) or `false` (real bets). If the variable is missing the bot stays in dry run.
5. **Test:** **Actions** tab > **Kalshi bot** > **Run workflow**, then look at `data/bot_log.csv`.

**Stop it any time:** **Actions** tab > **Kalshi bot** > **...** > **Disable workflow**, or set `DRY_RUN` to `true`.

Notes:
* Render's free server sleeps when idle. Each hourly run wakes it, which takes about a minute.
* GitHub sometimes runs scheduled jobs late or skips one. That is fine for this strategy.
* If the bot hits its drawdown limit it creates `data/PAUSED.flag`. Delete that file in GitHub to resume.
* To change settings like bet size, edit the defaults at the top of `kalshi_bot.py`. Render redeploys automatically.

## Running it yourself instead

1. `pip install -r requirements.txt`
2. Save your Kalshi key as `kalshi_private_key.pem` in this folder.
3. Copy `config.example.json` to `config.json` and fill in `api_key_id`.
4. `python tests/test_strategy.py`, then `python kalshi_bot.py` (dry run), then set `"dry_run": false` and run `python kalshi_bot.py --loop`.

`config.json` and `.pem` files are in `.gitignore`. Never commit or share them.

## Weekly email

Every Sunday evening (California time) `.github/workflows/weekly.yml` opens an issue in this repo titled like *Kalshi weekly: 12 bets, 11 wins, 1 losses*, with that week's settled bets, wins, losses, profit, current balance, and the honest edge score: the win rate (with its likely 95% range) compared with the win rate the prices implied, and whether the difference could still be luck (needs 10+ settled bets). `data/results_by_bucket.csv` has the same by 5c price bucket. Note the `net_return` column in the log is what a bet pays if it wins, not the expected profit; the realistic average edge on this strategy is around 1-2% per bet. GitHub emails new issues in your own repo to your GitHub email address. To get one now: **Actions > Weekly report > Run workflow**.

Settled bets are saved in `data/settlements.csv`, and `data/results_by_series.csv` shows all time wins, losses and profit per market series, to see which kinds of markets make money.

## Judging results

Give it at least 50 settled bets before deciding anything. Compare the latest line of `data/equity.csv` with your starting balance. If it is not ahead after that, disable the workflow rather than adding money.
