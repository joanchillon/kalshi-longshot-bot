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
kalshi_bot.py               the bot
config.example.json         settings template (copy to config.json)
requirements.txt            Python packages
tests/test_strategy.py      offline test of the decision logic
deploy/kalshi-bot.service   keeps the bot running on a Linux server
```

Files the bot creates while running (not committed): `bot_log.csv` (every order), `equity.csv` (balance over time), `state.json`, `PAUSED.flag`.

## Setup on your computer

1. Install Python 3.10 or newer.
2. Download this repo and open a terminal in its folder.
3. Install packages:
   ```
   pip install -r requirements.txt
   ```
4. On Kalshi: **Account & Security > API Keys > Create key**. Save the private key file into this folder as `kalshi_private_key.pem`. Copy the Key ID.
5. Copy `config.example.json` to `config.json` and paste your Key ID into `api_key_id`. Leave `"dry_run": true`.
6. Check the logic works:
   ```
   python tests/test_strategy.py
   ```
7. Dry run (no real orders):
   ```
   python kalshi_bot.py
   ```
   Look at the console and `bot_log.csv`. Lines start with `would_buy_no`.
8. When happy, set `"dry_run": false` in `config.json` and run:
   ```
   python kalshi_bot.py --loop
   ```

`config.json` and the `.pem` key are in `.gitignore`. Never commit or share them.

## Free hosting (Oracle Cloud Always Free)

1. Sign up at cloud.oracle.com/free (they verify with a card; Always Free resources are not charged).
2. Create a VM: **Compute > Instances > Create**, image Ubuntu, shape `VM.Standard.E2.1.Micro` (Always Free). Download the SSH key it offers.
3. Connect: `ssh -i your-key.key ubuntu@YOUR_VM_IP`
4. On the VM:
   ```
   sudo apt update && sudo apt install -y python3-venv git
   git clone https://github.com/YOUR_USER/kalshi-longshot-bot.git
   cd kalshi-longshot-bot
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   ```
5. Copy your secrets from your computer to the VM (run this on your computer):
   ```
   scp -i your-key.key config.json kalshi_private_key.pem ubuntu@YOUR_VM_IP:~/kalshi-longshot-bot/
   ```
6. Start it as a service so it survives reboots:
   ```
   sudo cp deploy/kalshi-bot.service /etc/systemd/system/
   sudo systemctl enable --now kalshi-bot
   ```
7. Check on it any time:
   ```
   sudo systemctl status kalshi-bot
   tail -n 20 ~/kalshi-longshot-bot/bot_log.csv
   tail -n 5 ~/kalshi-longshot-bot/equity.csv
   ```

## Judging results

Give it at least 50 settled bets before deciding anything. Compare the latest line of `equity.csv` with your starting balance. If it is not ahead after that, stop it (`sudo systemctl stop kalshi-bot`) rather than adding money.
