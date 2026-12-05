# Weather picks vs station forecasts (clean bt-v2 data, realistic fills)

Files: backtest_picks_trades.csv, backtest_picks_oos365_trades.csv. Last year split at 2026-07-10. Forecast = average of GFS MOS, NAM MOS and HRRR from the day before (12Z runs), used only for picks entered after 16Z the day before. Spread and bias fitted on the first half only: high sd 2.56F bias +0.28F (1619 days), low sd 2.61F bias +0.73F (1008 days).
Each cell: profit per $1 [90% range] filled picks / picks. Picks with a forecast: first half 2627, second half 3172, year before 1954.

### Tails (YES 2 to 4.5c), highs, by model chance of YES

| | first half | second half | year before |
|---|---|---|---|
| all | -1.7% [-5% to +2%] 157/185 | -2.0% [-5% to +1%] 214/274 | -1.1% [-6% to +3%] 92/115 (small) |
| model under 0.5% (market well above model) | -3.5% [-19% to +5%] 14/14 (small) | +4.1% [+4% to +4%] 11/14 (small) | +4.2% [+4% to +4%] 1/3 (small) |
| model 0.5 to 2% | -7.8% [-21% to +4%] 9/14 (small) | -11.8% [-23% to -1%] 22/31 (small) | +4.9% [+4% to +5%] 11/15 (small) |
| model 2 to 5% | -3.2% [-13% to +5%] 26/34 (small) | -4.6% [-14% to +2%] 38/43 (small) | +4.9% [+5% to +5%] 9/13 (small) |
| model 5%+ (market at or under model) | -0.6% [-4% to +2%] 108/123 | -0.4% [-3% to +3%] 143/186 | -2.8% [-9% to +2%] 71/84 (small) |

### Middles (YES 30 to 80c), highs, by gap

| | first half | second half | year before |
|---|---|---|---|
| all | -6.8% [-11% to -3%] 1390/1434 | -7.2% [-11% to -3%] 1570/1661 | -0.8% [-4% to +3%] 1791/1839 |
| gap under 0 (market under model) | +10.3% [-63% to +47%] 4/4 (small) | no fills | -100.0% [-100% to -100%] 1/1 (small) |
| gap 0 to 15 | -8.9% [-13% to -4%] 883/902 | -7.1% [-13% to -1%] 457/484 | -1.6% [-5% to +2%] 1061/1094 |
| gap 15 to 30 | -8.0% [-15% to -1%] 439/461 | -1.6% [-8% to +4%] 701/750 | -2.0% [-8% to +4%] 654/666 |
| gap 30+ (market far over model) | +28.2% [+6% to +49%] 64/67 (small) | -16.9% [-26% to -6%] 412/427 | +21.7% [-1% to +45%] 75/78 (small) |

### Tails (YES 2 to 4.5c), lows, by model chance of YES

| | first half | second half | year before |
|---|---|---|---|
| all | +1.0% [-1% to +2%] 355/512 | +0.8% [-1% to +2%] 504/711 | no fills |
| model under 0.5% (market well above model) | +4.5% [+4% to +5%] 11/24 (small) | +4.1% [+4% to +5%] 14/22 (small) | no fills |
| model 0.5 to 2% | +4.3% [+4% to +5%] 29/56 (small) | +4.2% [+4% to +5%] 21/44 (small) | no fills |
| model 2 to 5% | +0.3% [-6% to +5%] 52/90 (small) | +1.2% [-4% to +4%] 42/70 (small) | no fills |
| model 5%+ (market at or under model) | +0.7% [-2% to +2%] 263/342 | +0.5% [-1% to +2%] 427/575 | no fills |

### Middles (YES 30 to 80c), lows, by gap

| | first half | second half | year before |
|---|---|---|---|
| all | -4.4% [-11% to +2%] 456/496 | -6.7% [-14% to +0%] 472/526 | no fills |
| gap under 0 (market under model) | no fills | no fills | no fills |
| gap 0 to 15 | +5.4% [-2% to +14%] 241/264 | -11.2% [-21% to -2%] 191/217 | no fills |
| gap 15 to 30 | -14.2% [-26% to -1%] 156/167 | +3.3% [-9% to +16%] 182/202 | no fills |
| gap 30+ (market far over model) | -18.7% [-45% to +7%] 59/65 (small) | -16.6% [-41% to +6%] 99/107 (small) | no fills |

### Tails by number of models agreeing

| | first half | second half | year before |
|---|---|---|---|
| 1 model(s) | no fills | +4.1% [+4% to +5%] 8/10 (small) | no fills |
| 2 model(s) | no fills | +1.5% [-1% to +3%] 223/295 | no fills |
| 3 model(s) | +0.2% [-1% to +2%] 512/697 | -0.8% [-2% to +1%] 487/680 | -1.1% [-6% to +3%] 92/115 (small) |

### Tails by distance from forecast to the bracket edge (F)

| | first half | second half | year before |
|---|---|---|---|
| under 3F | +0.2% [-2% to +2%] 313/388 | +0.3% [-1% to +2%] 509/667 | -2.7% [-8% to +3%] 57/63 (small) |
| 3 to 6F | +0.1% [-2% to +2%] 170/265 | -1.0% [-4% to +2%] 175/269 | +0.9% [-7% to +5%] 29/43 (small) |
| 6 to 10F | -0.3% [-9% to +5%] 24/39 (small) | +0.8% [-5% to +4%] 34/48 (small) | +4.9% [+4% to +6%] 6/8 (small) |
| 10F+ | +4.2% [+4% to +5%] 5/5 (small) | no fills | no fills |

