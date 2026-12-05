# Backtest, last 365 days (run 2026-12-05 22:13 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather and sports show the plain rule; the live engine adds forecast and sharp odds checks on top.

Coverage: 8 part(s); markets not replayed because a slice ran out of time: 0, replay errors: 0.

Run: `{"commit": "96d5c63", "data_version": "bt-v2", "from_days_ago": 365, "run": "47572467096", "settings": {"BT_ALL": "1", "BT_DAYS": "365", "BT_LONG": "0", "BT_MAKERFEE": "0", "BT_MVE": "0", "BT_PARTS": "8", "BT_RULES": "{\"weather\": {\"skip_yes\": [99, 99]}}", "BT_TO": "0", "BT_TRADES": "1", "BT_WIDE": "1"}, "to_days_ago": 0}`  
Rows: 6051 picks replayed, 6051 under today's rules.


### What today's rules would have pick

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 2162 | 91% | 88c | +2.7% | +0.1% |
| culture | 399 | 91% | 88c | +3.4% | +0.6% |
| econ_release | 65 | 82% | 88c | -7.8% | -10.1% |
| elections | 92 | 99% | 90c | +10.4% | +7.4% |
| financial | 478 | 90% | 91c | -1.5% | -4.1% |
| mentions | 453 | 86% | 87c | -1.0% | -3.8% |
| politics | 184 | 92% | 88c | +4.4% | +1.6% |
| published | 229 | 92% | 89c | +3.6% | +1.1% |
| published_wk | 117 | 95% | 87c | +8.5% | +5.7% |
| skip | 21 | 76% | 90c | -15.3% | -17.5% |
| sports | 171 | 84% | 88c | -3.8% | -6.2% |
| tech | 215 | 93% | 89c | +4.5% | +1.9% |
| weather | 1465 | 92% | 89c | +2.5% | -0.7% |
| ALL | 6051 | 91% | 89c | +2.1% | -0.7% |

### Month by month (live rules)

| month | picks | NO won | profit per $1 (maker) | if paid the ask |
|---|---|---|---|---|
| 2026-10 | 10 | 70% | -20.9% | -22.9% |
| 2026-11 | 5218 | 91% | +3.0% | +0.2% |
| 2026-12 | 823 | 86% | -3.1% | -5.7% |

### Crypto picks the model blocked

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| crypto | 699 | 95% | 89c | +6.8% | +4.3% |
| ALL | 699 | 95% | 89c | +6.8% | +4.3% |

### Stock picks the model blocked

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|

### Filter counts

```
{
 "low_volume": 2415572,
 "settled_markets": 567224,
 "maker_fee_series": 70449,
 "too_short_lived": 155475,
 "replayed": 20799,
 "batched": 13126,
 "pick": 3117,
 "never_qualified": 17672,
 "cache_markets": 230967,
 "no_history": 10
}
```
