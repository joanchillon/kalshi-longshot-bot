# Backtest, last 30 days (run 2026-12-01 01:04 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather, sports, gas show the plain longshot rule; the live bot adds forecast, sharp odds and model checks on top.


### Every bet the rules would have placed

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 25 | 92% | 88c | +4.1% | +1.2% |
| financial | 3 | 100% | 86c | +15.8% | +12.4% |
| published | 3 | 100% | 81c | +23.5% | +19.0% |
| published_wk | 3 | 100% | 87c | +14.9% | +11.5% |
| sports | 2 | 100% | 91c | +9.9% | +7.5% |
| weather | 39 | 87% | 92c | -5.6% | -7.8% |
| ALL | 75 | 91% | 90c | +0.7% | -1.9% |

### Crypto with the Deribit model (what the bot does now)

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 1 | 0% | 91c | -100.0% | -100.0% |
| ALL | 1 | 0% | 91c | -100.0% | -100.0% |

### Crypto bets the model would have blocked

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 7 | 86% | 89c | -4.0% | -6.2% |
| ALL | 7 | 86% | 89c | -4.0% | -6.2% |

### Stock indexes with the VIX model (what the bot does now)

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|

### Stock index bets the model would have blocked

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|

### Filter counts

```
{
 "low_volume": 165958,
 "settled_markets": 32540,
 "too_short_lived": 6491,
 "sports_no_odds_check": 17716,
 "type_skip": 3725,
 "type_econ_release": 8,
 "type_other": 257,
 "maker_fee_series": 2809,
 "replayed": 1534,
 "never_qualified": 1297,
 "bet": 236,
 "no_history": 1
}
```
