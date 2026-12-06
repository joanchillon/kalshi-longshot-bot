# Weather tails: what survives a queue-proof fill test (Dec 6 2026)

Research only. Nothing live was changed. Script: `data/analysis/weather_sure_fills.py`.
Data: `data/backtest_picks_trades_wide.csv` (bt-v2, 31,081 weather tail orders, YES 2 to 4.5c, Dec 4 2025 to Dec 5 2026), split before and after Jun 1 2026.

## Why a new test

The backtest counts a resting NO as filled when a YES buyer merely touched our price. Live orders sit behind 900 to 2,000 contracts, so many of those "fills" never happen, and the ones that do happen are the ones the market moved against (adverse selection).
This test only counts a fill when a YES buyer paid MORE than our price. That sweeps our whole price level, so we surely filled no matter how deep the queue was. It is a lower bound. The old "touch" count is the upper bound. The truth sits between.

## Findings

1. **Today's live order (join best NO bid, 30 minute life) has no proven edge.**
   On sure fills it returns -0.43% (first half) and -0.16% (second half), negative in 8 of 13 months. Only the optimistic touch count makes it look positive (+0.7%). The +$11 live result on 12 tails is too small to say otherwise.

2. **Orders 2c below the best bid, left up for 24h, stay positive even on sure fills.**
   +1.66% [90%: +1.22 to +2.06] first half, +0.97% [+0.54 to +1.33] second half, positive in 12 of 13 months (October -0.10%). Bootstrap resamples whole days because tails on the same day share weather.
   Profit per order placed is +0.86c / +0.45c, against -0.09c / -0.03c for today's order.
   Order life does most of the work: 2c cheaper with a 30 minute life fills only 10% of the time and its interval includes zero.
   This confirms Candidate 2 from the Dec 5 report under a stricter fill model, and says the test should use a long life (hours, not 30 minutes).

3. **Caveat that still stands.** The year before (Dec 2024 to Dec 2025) has only 370 sure filled tail orders at 2c / 24h and returned about +0.1%, which is within noise (one loss moves ROI about 0.3%). The edge is real in the last year but thin and not guaranteed to persist.

4. **Filters did not add a reliable edge on top.** By city type (high, low, rain), bracket shape, price, hours left, time of day, prior hour YES buying, volume and spread, no bucket was clearly better than the base rule in both halves. Markets whose price was not falling in the previous 6h looked better (+3 to +4% first half, +1 to +1.7% second half) but those are only 5 to 10% of orders; worth watching, not acting on.

5. **"Certain NO" same-day brackets are not an edge.** Of 537 logged cases where the day's high had already passed every YES value, 529 were already priced at 100c NO and 8 at 99c. The market reacts at once.

6. **Bug found in that log (and the same-day weather check).** Every apparently mispriced "certain NO" row (25 rows, NO at 33 to 98c) was logged at 05:0x UTC, which is midnight in the Eastern time zone. The station high is cached for 10 minutes without remembering which day it belongs to, so just after midnight the previous day's high is used for the new day. Besides the log, `edges.weather_check` uses this result to pass same-day high markets as safe. Fixed on this branch: the cache entry now carries its local day and is refetched when the day changes (`tests/test_metar_day_rollover.py`, which fails on the old code). No live order was found that used this path (no same-day high picks between 04:00 and 06:00 UTC in `picks.csv`).

## Recommendation

* If Joan approves the split test (Candidate 2), run it as **2c below the best NO bid with orders left up for several hours (target 24h)**, not 30 minutes. Long life ties up cash in resting orders, so it must count toward the 70% cap.
* Treat today's join-and-renew order as roughly break even, not as a proven edge.
* Merge the METAR day fix after review (it changes a live check, so it needs Joan's approval).
