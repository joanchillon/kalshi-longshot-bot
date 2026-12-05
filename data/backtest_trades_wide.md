# Backtest, last 365 days (run 2026-12-05 21:33 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather and sports show the plain rule; the live engine adds forecast and sharp odds checks on top.

Coverage: 8 part(s); markets not replayed because a slice ran out of time: 0, replay errors: 0.

Run: `{"commit": "287ea5a", "data_version": "bt-v2", "from_days_ago": 365, "run": "47562389421", "settings": {"BT_ALL": "0", "BT_DAYS": "365", "BT_LONG": "0", "BT_MAKERFEE": "0", "BT_MVE": "0", "BT_PARTS": "8", "BT_TO": "0", "BT_TRADES": "1", "BT_WIDE": "1"}, "to_days_ago": 0}`  
Rows: 48906 picks replayed, 48906 under today's rules.


### What today's rules would have pick

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| elections | 2817 | 93% | 90c | +3.0% | +0.3% |
| financial | 12198 | 92% | 90c | +2.3% | -0.4% |
| politics | 1444 | 92% | 88c | +4.3% | +1.6% |
| weather | 32447 | 96% | 95c | +1.5% | -1.2% |
| ALL | 48906 | 95% | 93c | +1.9% | -0.9% |

### Month by month (live rules)

| month | picks | NO won | profit per $1 (maker) | if paid the ask |
|---|---|---|---|---|
| 2025-11 | 1 | 100% | +25.0% | +19.0% |
| 2025-12 | 910 | 95% | +1.7% | -1.0% |
| 2026-01 | 1941 | 95% | +0.8% | -1.9% |
| 2026-02 | 2876 | 95% | +1.8% | -0.9% |
| 2026-03 | 3751 | 95% | +2.0% | -0.7% |
| 2026-04 | 4116 | 95% | +1.3% | -1.4% |
| 2026-05 | 4064 | 95% | +1.4% | -1.3% |
| 2026-06 | 5137 | 94% | +1.7% | -1.0% |
| 2026-07 | 5608 | 94% | +1.1% | -1.7% |
| 2026-08 | 4946 | 95% | +2.2% | -0.7% |
| 2026-09 | 4496 | 95% | +2.0% | -0.8% |
| 2026-10 | 4864 | 95% | +2.4% | -0.4% |
| 2026-11 | 5643 | 95% | +3.3% | +0.4% |
| 2026-12 | 553 | 94% | +1.7% | -1.2% |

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
 "series_ours": 60168,
 "listed_markets": 411340,
 "listed_from_cache": 140837,
 "low_volume": 334261,
 "settled_markets": 211464,
 "too_short_lived": 4285,
 "replayed": 207167,
 "batched": 24748,
 "never_qualified": 164842,
 "pick": 41614,
 "no_history": 711,
 "cache_markets": 217841,
 "type_skip": 11,
 "listed_historical_markets": 0,
 "type_econ_release": 1
}
```
