# Kalshi Longshot Bot

A small bot that bets against longshots on Kalshi. It buys **NO** on markets where YES is priced between about 4¢ and 15¢, using resting limit orders, small bet sizes, and many unrelated markets. Positions are held until the market settles.

**Why this strategy:** research on over 300,000 Kalshi contracts (Bürgi, Deng and Whelan, *Makers and Takers: The Economics of the Kalshi Prediction Market*) found that cheap contracts win less often than their price implies, and that traders who post resting orders (makers) do better than those who take them. The edge is thin and has been shrinking, so treat this as an experiment, not guaranteed income.

> Not financial advice. You can lose the money in your account. Run it in dry run mode first.

## How it decides

| Question | Rule |
|---|---|
| Which markets | YES mid price 4¢ to 15¢, spread 3¢ or less, at least 300 contracts traded in 24h, closes between 12 hours and 7 days from now, no parlay (combo) markets |
| What price | Posts a NO bid 1¢ better than the best current NO bid and never crosses the spread (maker only) |
| Is it worth it | Needs at least 2% profit per win after an estimated fee |
| How much | 6% of account equity per market, always keeps 10% cash |
| Spreading risk | Max 1 position per event, max 2 per series, max 5 new orders per run |
| Ranking | Prefers higher return per day until settlement, weighted by trading volume |
| Unfilled orders | Cancelled after 4 hours, then repriced on the next run |
| Safety stop | If equity falls 30% below its peak, it stops and creates `PAUSED.flag`. Delete that file to resume |

All of these numbers can be changed in `config.json`.

## Files

```
kalshi_bot.py                  the bot
.github/workflows/bot.yml      runs the bot every hour on GitHub (free)
data/                          bot_log.csv and equity.csv, saved after each run
config.example.json            settings template for running it yourself
requirements.txt               Python packages
tests/test_strategy.py         offline test of the decision logic
deploy/kalshi-bot.service      optional: run on your own Linux server
```

## Running it on GitHub (free, no computer needed)

GitHub Actions runs the bot once an hour inside this private repo. A free GitHub account includes 2,000 minutes a month and each run takes about one minute.

1. **Create a Kalshi API key:** Kalshi > Account & Security > API Keys > Create key. Copy the Key ID and open the private key file it gives you.
2. **Add two secrets:** repo **Settings > Secrets and variables > Actions > Secrets > New repository secret**
   * `KALSHI_API_KEY_ID`: the Key ID
   * `KALSHI_PRIVATE_KEY`: the whole private key file, including the `BEGIN` and `END` lines
3. **Test run:** **Actions** tab > **Kalshi bot** > **Run workflow**. It starts in dry run mode, so it only logs what it *would* buy. Open `data/bot_log.csv` afterwards (lines start with `would_buy_no`).
4. **Go live:** **Settings > Secrets and variables > Actions > Variables > New repository variable**, name `DRY_RUN`, value `false`.
5. **Stop it any time:** **Actions** tab > **Kalshi bot** > **...** > **Disable workflow**, or set `DRY_RUN` back to `true`.

Notes:
* GitHub sometimes runs scheduled jobs late or skips one. That is fine for this strategy.
* If the bot hits its drawdown limit it creates `data/PAUSED.flag`. Delete that file in GitHub to resume.
* To change settings like bet size, edit the defaults at the top of `kalshi_bot.py`.

## Running it yourself instead

1. `pip install -r requirements.txt`
2. Save your Kalshi key as `kalshi_private_key.pem` in this folder.
3. Copy `config.example.json` to `config.json` and fill in `api_key_id`.
4. `python tests/test_strategy.py`, then `python kalshi_bot.py` (dry run), then set `"dry_run": false` and run `python kalshi_bot.py --loop`.

`config.json` and `.pem` files are in `.gitignore`. Never commit or share them.

## Judging results

Give it at least 50 settled bets before deciding anything. Compare the latest line of `data/equity.csv` with your starting balance. If it is not ahead after that, disable the workflow rather than adding money.
