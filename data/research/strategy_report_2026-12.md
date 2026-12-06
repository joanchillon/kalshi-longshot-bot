# Kalshi strategy research: results and recommendations (Dec 5 2026)

Production was not changed during this research (weather tails only, 70% cap). Every change below needs Joan's approval, one at a time.

## Bottom line

Kalshi prices are accurate. After fees, simply paying the ask loses money in almost every category, price range and lead time, and Kalshi soccer is as sharp as Pinnacle's closing line. Real edges are small and come from one effect, the longshot bias: very cheap outcomes are slightly overpriced, so the near-certain side is slightly underpriced. Two candidates survived every check:

1. **Late near-certain favorites, every non-sports category (new).** Best candidate.
2. **Cheaper, longer-lasting orders for the weather tails we already trade.** An execution upgrade.

Everything else was rejected.

## Data and method

* Clean trade-checked backtests (bt-v2, after the Dec 4 cache fix): last year and the year before with live rules; every cheap weather band (wide); sports favorites for the year before; all categories with resting orders.
* An independent market dataset built from Kalshi's public API: 3.43M settled non-parlay markets listed, 94k sampled (up to 30 per series, 12 per sports series, volume 500+), with bid/ask, volume and open interest from 1h to 168h before the end.
* Two biases found and removed:
  * Selecting markets by total volume favours markets whose YES happened (fix: count only volume traded before the snapshot).
  * Measuring "hours before the end" from the actual close leaks the outcome for markets that close early when their event happens (fix: measure from the scheduled end and drop snapshots after the real close).
  * Together these explained the huge politics and mentions "edges" (+40% to +75%), which vanished after the fix.
* Splits:
  * Early vs late (markets ending before or after Apr 1 2026).
  * First half vs second half of the last year (split Jul 10 2026), and the year before.
  * A rule only counts if it holds in every period.
* Costs: the 7% taker fee formula; resting orders use the real trade tape, with a fill share calibrated on 328 live orders.

## Candidate 1: late near-certain favorites (non-sports)

**Rule:** buy YES at the ask when it is 94 to 98c, 1 to 6 hours before the market ends. Conditions:
* spread 2c or less;
* quote under 1 hour old;
* 100+ contracts traded in the 8 days before;
* sports excluded.

| check | early set | late set |
|---|---|---|
| Main data (1 bet per market) | 290 bets, win 99.0%, ROI +2.2% [+1.1% to +3.0%], EV +2.1c per contract, 3 losses, worst drop 1.0 bet | 788 bets, win 98.7%, ROI +1.7% [+1.1% to +2.3%], EV +1.65c, 10 losses, worst drop 1.8 bets |
| Bias-free timing (scheduled end) | 30 bets, ROI +3.4%, 0 losses | 47 bets, ROI +2.6%, 0 losses |
| Fixed-schedule categories only (no early close possible) | 47 bets, +2.9% | 277 bets, +1.7% [+0.6% to +2.5%] |

* **By category:** positive in every non-sports category. Entertainment +2.5%, politics +2.4%, financials +2.0%, economics +1.7%, elections +1.5%, mentions +0.9%. Sports loses (-0.5% to -3.2%).
* **By price:**
  * 94-98c is the sweet spot (+1.5% to +2.9%).
  * 98-99c earns about +0.5%, and 99-100c earns nothing.
  * 90-94c loses.
* **By month:** positive in most months; the worst months were Jun 2026 (-0.7%) and Aug 2026 (-0.3%).
* **Robustness:** with no volume filter it is +1.05%; with 1,000+ volume, +1.15%. Wider spreads (up to 4c) drop it to +0.5%, so quote quality matters.
* **Capacity:** about 15 to 25 qualifying markets a day across all of Kalshi. At $5 a bet and +2%, that is roughly $1.5 to $2.5 a day.
* **Risks:**
  * Losses are rare but total, about 1 in 100 bets.
  * The data has hourly snapshots, so how much size is really available at the ask is unproven.
  * The fill model here is buying at the quoted ask, not resting orders.
* **Verdict:** best candidate, but not ready to go live directly. Next step is a **2 week shadow test** inside the live engine: find and log each qualifying market with the live order book and the price we would pay, with no orders. Go live only if the shadow results match, at small size within the current 70% cap.

## Candidate 2: weather tail orders 1-2c cheaper, kept up longer

Today the bot joins the best NO bid and its orders expire after 30 minutes. On the real trade tape (last year, weather tails 2-4.5c):

| order | first half | second half |
|---|---|---|
| join best bid (today), realistic fills | 14,797 bets, win 96.7%, ROI +0.8% [+0.5% to +1.0%], worst drop 16 bets | 10,856 bets, ROI +0.8% [+0.5% to +1.1%], worst drop 11 bets |
| 1c cheaper | ROI +1.3% [+1.0% to +1.6%] | +1.2% [+0.9% to +1.6%] |
| 2c cheaper | 10,852 bets, win 95.6%, ROI +1.8% [+1.5% to +2.1%], worst drop 11 bets | 7,651 bets, ROI +1.6% [+1.2% to +2.0%], worst drop 9 bets |
| 2c cheaper, only trades that went through our price | +1.4% [+1.0% to +1.8%] | +1.1% [+0.6% to +1.6%] |

* Profit per order placed rises about 40 to 70% (0.65c to 1.1c per $1 order).
* **Order lifetime matters:** with orders limited to 30 minutes, profit per order drops to 0.1 to 0.4c. Most of the gain needs orders resting for hours.
* **Caveat:** the year before (only 312 weather tail bets) lost about 0.9% at every price offset, so the weather tail edge itself is thin and not guaranteed.
* **Verdict:** low-risk upgrade to the strategy already live. Suggest testing it on half of new weather tail orders (cheaper and longer) for 2 to 3 weeks and comparing.

## Rejected (with the evidence)

| idea | result | why rejected |
|---|---|---|
| Sports favorites (NO at YES 50-70c) | year before +1.1% [-8% to +11%] on clean data; taker side loses 4 to 13% | the old +22% came from the cache bug; no edge |
| Betting Kalshi soccer against Pinnacle | Kalshi Brier 0.1933 vs Pinnacle closing 0.1940; following the disagreements loses 6 to 15% | Kalshi is as sharp as Pinnacle |
| Weather forecasts (GFS/NAM MOS, HRRR) | model said 27% when reality was 40 to 47%; the market price matched reality | market beats the models; no filter held up |
| Same-day station readings for weather | no consistent pattern, small slices | no edge |
| Weather middles (NO at 30-80c) | -8.8% / -7.3% / -4.1% | loses in every period |
| Cheap NO band (politics/finance/elections) | -6% to -58% | loses |
| Stop losses | weather tails: hold +1.0% vs stops -0.2% to +0.8% | never better than holding |
| Longshot NO as a taker (YES 3-10c) | -0.3% to -2.0% | fee and spread eat it |
| Resting NO orders in other categories | no category positive with enough bets; crypto 5-10c +3.1% / +2.6% is a weak lead | too small, recheck later |
| Weather tail filters (city, volume, timing, momentum) | no filter held in both halves; city results did not repeat (correlation 0.01) | overfitting |

## Calibration answer (Joan's question 5)

* **The market:** when it says 60%, it happens about 57 to 60% of the time. Prices are well calibrated in every band from 3c to 97c. The only consistent gap is at the extremes (longshots slightly overpriced).
* **Our weather model:** badly calibrated. Its day-before forecast spread is too wide, so it never says more than about 30%, while those brackets hit 40 to 47%. It should not be used to pick bets.

## Recommendations, in order

1. **Approve a shadow test of Candidate 1:** log only, no orders, 2 weeks, plus a daily summary.
2. **Approve a split test of Candidate 2** on weather tails: half of new orders 2c cheaper with a longer life, same 70% cap.
3. **Keep sizing and risk as they are:** 3% per pick, 70% cap, drawdown pause from the new peak. Kelly sizing would allow more, but tail losses cluster on the same weather system, so the cap should not rise until Candidate 1 is proven live.
4. **Stop spending time on** sports, forecast models and maker strategies in other categories. The data says the market is too efficient there.

Scripts (data/analysis): calibration.py, late_favorites.py, mos_gap.py, nowcast_gap.py, exits_test.py. The market dataset collectors live outside the repo (/home/claude/mkt).
