# HRRR, GFS MOS and NAM MOS vs what the engine uses (Open-Meteo), day-before forecasts

Actual = ASOS station high/low (IEM). Only city-days every source has.

## Forecast miss (mean absolute error, F)

| | Open-Meteo | HRRR | GFS MOS | NAM MOS |
|---|---|---|---|---|
| daily high (8692 days) | 2.38 | 2.68 | 2.39 | 2.49 |
| daily low (4863 days) | 3.17 | 3.03 | 2.18 | 2.25 |

## Money: 9% bets chosen by each source instead of Open-Meteo ($100, $5 cap, cautious fills)

Live: H1 $9080 / H2 $9698 / year before $3366. Noise about ±3%.

| source | markets | sigma | 9% bets (H1/H2/PY) | total gains vs live (H1/H2/PY) | worst drop |
|---|---|---|---|---|---|
| HRRR | highs instead | 3.7 | 1032/1096/899 | +1% / +4% / +0% | 29/19/18% |
| HRRR | highs OR | 3.7 | 1109/1138/946 | +2% / +5% / +3% | 29/19/15% |
| HRRR | highs AND | 3.7 | 847/972/790 | -1% / -1% / -3% | 29/37/23% |
| HRRR | highs skip gap<0 | 3.7 | 924/1014/837 | +0% / +0% / +0% | 29/35/20% |
| HRRR | lows instead | 3.1 | 499/304/0 | -1% / -1% / +0% | 29/35/20% |
| HRRR | lows OR | 3.1 | 545/324/0 | -0% / -0% / +0% | 29/35/20% |
| HRRR | lows AND | 3.1 | 474/288/0 | -0% / -1% / +0% | 29/35/20% |
| HRRR | lows skip gap<0 | 3.1 | 520/308/0 | +0% / +0% / +0% | 29/35/20% |
| GFS MOS | highs instead | 2.7 | 737/854/607 | -3% / -10% / -10% | 20/61/15% |
| GFS MOS | highs OR | 2.7 | 1147/1123/946 | +4% / +2% / +1% | 35/36/15% |
| GFS MOS | highs AND | 2.7 | 514/745/498 | -7% / -10% / -11% | 15/47/20% |
| GFS MOS | highs skip gap<0 | 2.7 | 924/1014/837 | +0% / +0% / +0% | 29/35/20% |
| GFS MOS | lows instead | 2.7 | 425/267/0 | -1% / -4% / +0% | 29/50/20% |
| GFS MOS | lows OR | 2.7 | 595/340/0 | +0% / +2% / +0% | 29/25/20% |
| GFS MOS | lows AND | 2.7 | 350/235/0 | -1% / -6% / +0% | 29/52/20% |
| GFS MOS | lows skip gap<0 | 2.7 | 520/308/0 | +0% / +0% / +0% | 29/35/20% |
| NAM MOS | highs instead | 3.7 | 997/777/809 | +1% / -10% / -2% | 24/35/15% |
| NAM MOS | highs OR | 3.7 | 1212/1120/992 | +2% / +1% / +7% | 31/35/15% |
| NAM MOS | highs AND | 3.7 | 709/671/654 | -1% / -11% / -9% | 24/35/20% |
| NAM MOS | highs skip gap<0 | 3.7 | 924/1014/837 | +0% / +0% / +0% | 29/35/20% |
| NAM MOS | lows instead | 2.7 | 429/198/0 | +0% / -4% / +0% | 29/53/20% |
| NAM MOS | lows OR | 2.7 | 594/324/0 | +1% / -0% / +0% | 29/35/20% |
| NAM MOS | lows AND | 2.7 | 355/182/0 | -1% / -4% / +0% | 29/53/20% |
| NAM MOS | lows skip gap<0 | 2.7 | 520/308/0 | +0% / +0% / +0% | 29/35/20% |
| random same-size set (control) | highs | | | -15% / -13% / -26% | 15/39/14% |
| random same-size set (control) | highs | | | -13% / -17% / -34% | 33/45/23% |
| random same-size set (control) | highs | | | -17% / -13% / -38% | 22/41/20% |
