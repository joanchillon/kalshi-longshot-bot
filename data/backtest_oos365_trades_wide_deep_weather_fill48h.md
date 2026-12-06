# Backtest, last 730 days (run 2026-12-06 08:49 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather and sports show the plain rule; the live engine adds forecast and sharp odds checks on top.

Coverage: 8 part(s); markets not replayed because a slice ran out of time: 0, replay errors: 0.

Run: `{"commit": "eb3cff7", "data_version": "bt-v2", "from_days_ago": 730, "run": "47629235753", "settings": {"BT_ALL": "0", "BT_DAYS": "730", "BT_FILL_DEEP": "1", "BT_FILL_HOURS": "48", "BT_LONG": "0", "BT_MAKERFEE": "0", "BT_MVE": "0", "BT_ONLY_TYPES": "weather", "BT_PARTS": "8", "BT_TO": "365", "BT_TRADES": "1", "BT_WIDE": "1"}, "to_days_ago": 365}`  
Rows: 5800 picks replayed, 5800 under today's rules.


### What today's rules would have pick

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| weather | 5800 | 96% | 94c | +1.4% | -1.8% |
| ALL | 5800 | 96% | 94c | +1.4% | -1.8% |

### Month by month (live rules)

| month | picks | NO won | profit per $1 (maker) | if paid the ask |
|---|---|---|---|---|
| 2024-12 | 442 | 94% | -1.0% | -4.4% |
| 2025-01 | 473 | 96% | +0.9% | -2.4% |
| 2025-02 | 432 | 95% | +0.5% | -2.7% |
| 2025-03 | 478 | 96% | +1.8% | -1.4% |
| 2025-04 | 481 | 96% | +1.7% | -1.4% |
| 2025-05 | 458 | 94% | +0.4% | -2.8% |
| 2025-06 | 447 | 97% | +2.9% | -0.4% |
| 2025-07 | 443 | 96% | +1.7% | -1.6% |
| 2025-08 | 451 | 96% | +1.5% | -1.7% |
| 2025-09 | 451 | 94% | +0.4% | -2.9% |
| 2025-10 | 546 | 97% | +3.0% | +0.0% |
| 2025-11 | 572 | 96% | +2.2% | -0.8% |
| 2025-12 | 126 | 97% | +2.5% | -0.3% |

### Crypto picks the model blocked

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|

### Stock picks the model blocked

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|

### Filter counts

```
{
 "series_total": 139560,
 "series_ours": 5032,
 "listed_markets": 0,
 "listed_from_cache": 14794,
 "settled_markets": 14794,
 "replayed": 14794,
 "batched": 0,
 "never_qualified": 9021,
 "pick": 5754,
 "no_history": 19,
 "cache_markets": 191105
}
```
