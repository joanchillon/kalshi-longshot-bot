# Backtest, last 30 days (run 2026-12-01 00:25 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather, sports, gas show the plain longshot rule; the live bot adds forecast, sharp odds and model checks on top.


### Every bet the rules would have placed

| type | bets | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 24 | 92% | 88c | +3.7% | +0.9% |
| financial | 3 | 100% | 86c | +15.8% | +12.4% |
| other | 13 | 85% | 89c | -4.8% | -7.3% |
| published | 3 | 100% | 81c | +23.5% | +19.0% |
| published_wk | 3 | 100% | 87c | +14.9% | +11.5% |
| sports | 114 | 82% | 88c | -7.4% | -9.9% |
| weather | 56 | 84% | 90c | -6.3% | -8.7% |
| ALL | 216 | 84% | 88c | -4.7% | -7.2% |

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
 "low_volume": 165620,
 "settled_markets": 32891,
 "too_short_lived": 6492,
 "type_skip": 3688,
 "maker_fee_series": 2973,
 "type_econ_release": 3,
 "sports_sampled_out": 11894,
 "replayed": 7841,
 "never_qualified": 7131,
 "bet": 699,
 "no_history": 11
}
```
