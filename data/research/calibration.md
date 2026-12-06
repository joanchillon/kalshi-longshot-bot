# Kalshi price calibration, every category (clean sample, after taker fees)

55226 settled markets (up to 30 per series, 12 per sports series, volume 500+), ends 2024-06-30 to 2026-12-11. Early = ended before 2026-04-01, late = after. Quotes with a spread over 6c or older than 6h are dropped. ROI = profit per $1 buying at the ask with the 7% taker fee.

Categories: Sports 23916, Entertainment 9054, Economics 4437, Mentions 3521, Politics 3039, Climate and Weather 2972, Financials 2608, Elections 1942, Science and Technology 1534, Commodities 1212, Crypto 752, Companies 85, World 81, Health 41, Social 21, Transportation 10, Culture 1

## All categories, 24h before the end

| price | markets | avg price | YES happened | buy YES ROI | buy NO ROI |
|---|---|---|---|---|---|
| 0-3c | 6971 | 1.0 | 0.2% | -87.3% | +0.3% |
| 3-6c | 1154 | 4.0 | 3.1% | -45.6% | -0.5% |
| 6-10c | 802 | 7.7 | 8.0% | -15.8% | -2.1% |
| 10-20c | 1187 | 14.4 | 12.6% | -24.3% | -0.2% |
| 20-35c | 1193 | 27.0 | 23.4% | -21.3% | +1.4% |
| 35-50c | 983 | 42.1 | 40.9% | -9.4% | -2.8% |
| 50-65c | 932 | 57.0 | 54.3% | -9.3% | -0.6% |
| 65-80c | 744 | 71.9 | 68.5% | -8.1% | +2.0% |
| 80-90c | 511 | 85.3 | 85.9% | -1.7% | -16.7% |
| 90-94c | 338 | 91.9 | 91.1% | -2.8% | -11.5% |
| 94-97c | 423 | 95.5 | 97.6% | +0.6% | -62.3% |
| 97-100c | 2033 | 98.9 | 99.5% | -0.0% | -76.9% |

## All categories, 3h before the end

| price | markets | avg price | YES happened | buy YES ROI | buy NO ROI |
|---|---|---|---|---|---|
| 0-3c | 6516 | 0.9 | 0.4% | -76.5% | -0.0% |
| 3-6c | 1124 | 4.1 | 3.4% | -41.4% | -0.9% |
| 6-10c | 870 | 7.7 | 6.3% | -31.8% | -0.1% |
| 10-20c | 1346 | 14.7 | 16.3% | -2.5% | -4.0% |
| 20-35c | 2013 | 27.0 | 27.1% | -7.8% | -3.2% |
| 35-50c | 1853 | 42.4 | 45.1% | -0.0% | -9.1% |
| 50-65c | 1497 | 56.7 | 53.8% | -9.6% | +0.3% |
| 65-80c | 915 | 71.8 | 67.5% | -9.1% | +5.7% |
| 80-90c | 554 | 84.6 | 83.4% | -3.7% | -5.2% |
| 90-94c | 207 | 91.8 | 91.8% | -1.9% | -18.8% |
| 94-97c | 255 | 95.5 | 98.8% | +1.7% | -81.4% |
| 97-100c | 2423 | 99.1 | 99.8% | -0.1% | -88.1% |

## Cells profitable after costs in BOTH the early and the late set (2%+ each)

288 cells tested (category x lead time x price x side), 1 pass. With this many cells some pass by luck: about 1 in 20 of no-edge cells clear a single 90% check, so a pass here is a lead to confirm, not a result.

| category | lead | price | buy | early n | early ROI | late n | late ROI | late 90% range |
|---|---|---|---|---|---|---|---|---|
| Economics | 6h | 97-100c | NO | 70 | +14.9% | 61 | +125.6% | -100% to +335% |

Null check: if every market were priced exactly right, 1 of these 288 cells would still pass (vs 1 real).

## Hypotheses fixed in advance

| idea | set | markets | win rate | ROI after fee | 90% range | worst category (n 50+) |
|---|---|---|---|---|---|---|
| late favorites: buy YES at 94-99c, 3h before the end | early | 253 | 98.4% | +0.1% | -2.3% to +1.8% | Entertainment +2.0% (125) |
| late favorites: buy YES at 94-99c, 3h before the end | late | 510 | 99.4% | +1.1% | +0.1% to +1.8% | Science and Technology +1.4% (64) |
| late favorites: buy YES at 94-99c, 1h before the end | early | 240 | 97.1% | -1.8% | -4.3% to +0.4% | Entertainment -2.1% (97) |
| late favorites: buy YES at 94-99c, 1h before the end | late | 491 | 99.4% | +0.8% | -0.3% to +1.9% | Financials -0.9% (94) |
| late favorites: buy YES at 90-94c, 3h before the end | early | 86 | 93.0% | -0.9% | -6.2% to +2.9% |  |
| late favorites: buy YES at 90-94c, 3h before the end | late | 121 | 90.9% | -2.7% | -7.8% to +1.8% | Sports +1.8% (76) |
| late underdogs: buy YES at 10-35c, 3h before the end | early | 725 | 21.0% | -12.0% | -20.0% to -2.0% | Sports -14.0% (405) |
| late underdogs: buy YES at 10-35c, 3h before the end | late | 2634 | 23.2% | -4.8% | -10.1% to +0.2% | Economics -27.5% (51) |
| longshot NO: buy NO when YES is 3-10c, 24h before | early | 914 | 94.6% | -1.6% | -3.0% to -0.3% | Elections -8.3% (59) |
| longshot NO: buy NO when YES is 3-10c, 24h before | late | 1042 | 95.1% | -0.9% | -2.2% to +0.3% | Sports -3.6% (353) |
| longshot NO: buy NO when YES is 3-10c, 3h before | early | 558 | 95.3% | -1.1% | -3.1% to +0.4% | Entertainment -3.3% (259) |
| longshot NO: buy NO when YES is 3-10c, 3h before | late | 1436 | 95.3% | -0.3% | -1.3% to +0.8% | Sports -0.4% (1115) |
| mid NO: buy NO when YES is 35-65c, 24h before | early | 773 | 56.8% | +5.1% | -0.7% to +10.5% | Sports -8.6% (266) |
| mid NO: buy NO when YES is 35-65c, 24h before | late | 1142 | 49.7% | -6.7% | -11.2% to -2.2% | Economics -15.0% (84) |

