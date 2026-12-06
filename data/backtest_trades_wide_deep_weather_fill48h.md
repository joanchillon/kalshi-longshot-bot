# Backtest, last 365 days (run 2026-12-06 09:50 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather and sports show the plain rule; the live engine adds forecast and sharp odds checks on top.

Coverage: 8 part(s); markets not replayed because a slice ran out of time: 0, replay errors: 0.

Run: `{"commit": "eb3cff7", "data_version": "bt-v2", "from_days_ago": 365, "run": "47629237541", "settings": {"BT_ALL": "0", "BT_DAYS": "365", "BT_FILL_DEEP": "1", "BT_FILL_HOURS": "48", "BT_LONG": "0", "BT_MAKERFEE": "0", "BT_MVE": "0", "BT_ONLY_TYPES": "weather", "BT_PARTS": "8", "BT_TO": "0", "BT_TRADES": "1", "BT_WIDE": "1"}, "to_days_ago": 0}`  
Rows: 32426 picks replayed, 32426 under today's rules.


### What today's rules would have pick

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| weather | 32426 | 96% | 95c | +1.6% | -1.2% |
| ALL | 32426 | 96% | 95c | +1.6% | -1.2% |

### Month by month (live rules)

| month | picks | NO won | profit per $1 (maker) | if paid the ask |
|---|---|---|---|---|
| 2025-12 | 743 | 96% | +1.1% | -1.5% |
| 2026-01 | 1708 | 96% | +1.2% | -1.5% |
| 2026-02 | 2470 | 96% | +1.9% | -0.7% |
| 2026-03 | 2986 | 96% | +2.0% | -0.7% |
| 2026-04 | 3179 | 96% | +2.0% | -0.7% |
| 2026-05 | 3164 | 96% | +1.3% | -1.5% |
| 2026-06 | 2955 | 96% | +1.3% | -1.5% |
| 2026-07 | 3454 | 96% | +0.9% | -1.9% |
| 2026-08 | 3030 | 96% | +1.6% | -1.2% |
| 2026-09 | 2937 | 96% | +1.7% | -1.1% |
| 2026-10 | 2856 | 96% | +1.3% | -1.5% |
| 2026-11 | 2647 | 97% | +1.9% | -0.9% |
| 2026-12 | 297 | 97% | +1.6% | -1.3% |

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
 "listed_markets": 89155,
 "listed_from_cache": 89701,
 "low_volume": 46901,
 "settled_markets": 128440,
 "too_short_lived": 79,
 "replayed": 128361,
 "batched": 4844,
 "never_qualified": 96278,
 "pick": 32056,
 "cache_markets": 469394,
 "no_history": 27
}
```
