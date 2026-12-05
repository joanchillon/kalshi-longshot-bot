# Backtest report

Files: `backtest_picks_trades.csv`, `backtest_picks_oos365_trades.csv`. Last year split at 2026-07-10.
* `backtest_picks_trades.csv`: # Backtest, last 365 days (run 2026-12-04 22:13 UTC) (made before runs were recorded: check it is the run you expect)
* `backtest_picks_oos365_trades.csv`: # Backtest, last 730 days (run 2026-12-04 19:02 UTC) (made before runs were recorded: check it is the run you expect)
Each cell: profit per $1 [90% range] filled picks / picks. Flat $1 per pick.
Realistic fill share when the tape only touched our price: {"all": 0.542, "weather": 0.734, "sports": 0.302, "other": 0.733}.

## Realistic fills

| | First half | Second half | Year before |
|---|---|---|---|
| **All** | -5.5% [-7% to -4%] 5577/6510 | -5.3% [-8% to -3%] 5521/6531 | -5.7% [-8% to -3%] 2661/2837 |
| cheap NO band (elections) | +14.2% [-18% to +51%] 127/138 | -3.4% [-20% to +15%] 297/323 | -43.0% [-73% to -6%] 29/31 (small) |
| cheap NO band (financial) | -28.7% [-46% to -12%] 171/178 | -6.0% [-16% to +5%] 523/570 | +76.0% [+1% to +169%] 14/14 (small) |
| cheap NO band (politics) | -41.8% [-64% to -17%] 98/118 (small) | -41.0% [-66% to -17%] 97/139 (small) | -58.0% [-78% to -34%] 101/126 |
| politics tail | +2.5% [-5% to +9%] 64/84 (small) | +5.2% [-2% to +11%] 42/90 (small) | -1.8% [-11% to +6%] 57/72 (small) |
| weather middle | -8.8% [-12% to -6%] 2844/3002 | -7.3% [-10% to -4%] 2973/3193 | -4.1% [-7% to -1%] 2148/2216 |
| weather tail | +1.0% [+0% to +2%] 2273/2990 | +0.6% [-0% to +1%] 1589/2216 | -0.9% [-3% to +1%] 312/378 |

## Conservative fills

| | First half | Second half | Year before |
|---|---|---|---|
| **All** | -6.9% [-9% to -5%] 4954/6510 | -6.8% [-9% to -4%] 4992/6531 | -6.1% [-9% to -3%] 2555/2837 |
| cheap NO band (elections) | +13.2% [-20% to +50%] 119/138 | -4.2% [-23% to +17%] 237/323 | -32.1% [-69% to +10%] 23/31 (small) |
| cheap NO band (financial) | -30.2% [-45% to -14%] 169/178 | -12.0% [-21% to -2%] 500/570 | +76.0% [+1% to +169%] 14/14 (small) |
| cheap NO band (politics) | -47.7% [-71% to -23%] 84/118 (small) | -34.5% [-62% to -6%] 77/139 (small) | -56.5% [-77% to -38%] 91/126 (small) |
| politics tail | +4.9% [-3% to +11%] 50/84 (small) | +8.0% [-1% to +13%] 28/90 (small) | -4.1% [-14% to +5%] 46/72 (small) |
| weather middle | -9.9% [-13% to -7%] 2790/3002 | -8.3% [-11% to -5%] 2930/3193 | -4.7% [-8% to -2%] 2123/2216 |
| weather tail | +0.4% [-0% to +1%] 1742/2990 | -0.2% [-1% to +1%] 1220/2216 | -1.8% [-4% to +0%] 258/378 |

## Optimistic fills

| | First half | Second half | Year before |
|---|---|---|---|
| **All** | -5.1% [-7% to -3%] 5577/6510 | -4.8% [-7% to -2%] 5521/6531 | -5.5% [-8% to -3%] 2661/2837 |
| cheap NO band (elections) | +14.5% [-17% to +51%] 127/138 | -3.2% [-20% to +16%] 297/323 | -46.2% [-75% to -9%] 29/31 (small) |
| cheap NO band (financial) | -28.2% [-45% to -11%] 171/178 | -3.9% [-14% to +8%] 523/570 | +76.0% [+1% to +169%] 14/14 (small) |
| cheap NO band (politics) | -40.0% [-62% to -15%] 98/118 (small) | -42.9% [-67% to -20%] 97/139 (small) | -58.4% [-78% to -35%] 101/126 |
| politics tail | +1.8% [-6% to +8%] 64/84 (small) | +4.5% [-4% to +11%] 42/90 (small) | -1.1% [-10% to +7%] 57/72 (small) |
| weather middle | -8.5% [-11% to -6%] 2844/3002 | -6.9% [-10% to -4%] 2973/3193 | -3.8% [-7% to -0%] 2148/2216 |
| weather tail | +1.2% [+1% to +2%] 2273/2990 | +0.8% [-0% to +2%] 1589/2216 | -0.7% [-3% to +1%] 312/378 |

## Risk (realistic fills)

| | First half | Second half | Year before |
|---|---|---|---|
| fill rate | 86% | 85% | 94% |
| NO won | 69% | 59% | 59% |
| avg win per $1 | +37% | +61% | +60% |
| avg loss per $1 | -100% | -100% | -100% |
| worst drop ($ on $1 picks) | $316.3 | $286.5 | $165.9 |
| longest losing streak | 8 | 8 | 8 |

## By price band (realistic)

| | First half | Second half | Year before |
|---|---|---|---|
| 0-5c | +1.0% [+0% to +2%] 2273/2990 | +0.6% [-0% to +1%] 1589/2216 | -0.9% [-3% to +1%] 312/378 |
| 5-10c | +3.6% [-5% to +8%] 25/34 (small) | +5.0% [-2% to +9%] 23/50 (small) | -12.7% [-28% to -0%] 28/37 (small) |
| 10-20c | +1.7% [-11% to +11%] 39/49 (small) | +5.4% [-9% to +17%] 19/40 (small) | +7.8% [-4% to +17%] 28/34 (small) |
| 20-30c | no fills | no fills | +25.0% [+25% to +25%] 1/1 (small) |
| 30-50c | -6.4% [-9% to -4%] 2347/2487 | -3.9% [-7% to -1%] 1821/1990 | -2.6% [-6% to +0%] 1893/1953 |
| 50-70c | -21.0% [-30% to -13%] 567/590 | -8.7% [-14% to -4%] 1461/1565 | -15.4% [-26% to -2%] 283/300 |
| 70-90c | -14.7% [-33% to +2%] 319/350 | -16.0% [-29% to -3%] 592/651 | -46.7% [-69% to -25%] 115/133 |
| 90-101c | -100.0% [-100% to -100%] 7/9 (small) | -36.4% [-100% to +88%] 16/19 (small) | -100.0% [-100% to -100%] 1/1 (small) |

## Month by month (realistic)

| month | result |
|---|---|
| 2024-11 | -100.0% [-100% to -100%] 1/1 (small) |
| 2024-12 | +2.9% [-7% to +13%] 205/216 |
| 2025-01 | -12.2% [-21% to -3%] 257/284 |
| 2025-02 | -5.5% [-14% to +6%] 194/218 |
| 2025-03 | -4.5% [-13% to +4%] 220/234 |
| 2025-04 | -5.2% [-15% to +3%] 210/225 |
| 2025-05 | -6.1% [-15% to +3%] 208/222 |
| 2025-06 | -1.5% [-10% to +7%] 214/228 |
| 2025-07 | +3.6% [-6% to +15%] 226/241 |
| 2025-08 | -13.2% [-22% to -4%] 219/231 |
| 2025-09 | -1.4% [-11% to +8%] 223/230 |
| 2025-10 | -15.5% [-25% to -7%] 235/245 |
| 2025-11 | -6.4% [-14% to +3%] 234/244 |
| 2025-12 | -1.0% [-9% to +7%] 260/284 |
| 2026-01 | +0.0% [-5% to +6%] 504/551 |
| 2026-02 | -9.1% [-14% to -5%] 696/753 |
| 2026-03 | -8.9% [-13% to -5%] 822/904 |
| 2026-04 | -6.1% [-10% to -2%] 975/1144 |
| 2026-05 | -0.2% [-6% to +5%] 969/1242 |
| 2026-06 | -10.8% [-16% to -7%] 1044/1264 |
| 2026-07 | -1.7% [-7% to +4%] 1191/1377 |
| 2026-08 | -6.3% [-11% to -1%] 1207/1395 |
| 2026-09 | -3.7% [-9% to +1%] 996/1226 |
| 2026-10 | -7.2% [-12% to -3%] 1130/1377 |
| 2026-11 | -4.5% [-9% to +0%] 1216/1424 |
| 2026-12 | -14.3% [-30% to +0%] 103/118 |

## Live checks rebuilt here

* type price ranges and timing (rules.allows, in the replay)
* order price per type (engine.order_price, in the replay)
* cheap NO band: skip favorites whose YES rose 25c+ in 6 hours
* weather tails: skip 2,000+ contracts a day
* sports favorites: skip Dota 2
* single stock and election 6-20c tails: test mode, not bought
* financial model veto (backtest 'live' column)
* series and date vetoes from edges.check(): dropped series, touch markets, crypto ranges and cheapest crypto, gas midweek, non single stock financial, insider series words
* engine checks: recent move since yesterday, rise since open (first candle), news windows; low volume and low return are applied in the replay

## Live checks NOT rebuilt (history doesn't have them)

* weather: severe warnings, hot tails, same-day reading in play, same-day cutoff, same-day lows, forecast veto
* sports tails: sportsbook fair price check (no odds history; sports favorites skip it live too)
* stocks: earnings day calendar, same day only, stock model veto (tails are in test mode anyway)
* gas: price model veto
* insider risk from market titles and categories (titles not in history)
* Polymarket disagreement veto (politics and election tails)
* maker fee series (fee type not in history)
* auto blocks from live results (category, price band)
* order book YES pressure (no order book history)
* real fee type per series (live redoes the return check with it)
* live guard pulling orders when YES rises
* weather add-on buys
* per city / series / event slot limits and cash limits
* one pick per event (the replay keeps only the first pick of each event, so a weather tail and middle in the same event can't both appear)
