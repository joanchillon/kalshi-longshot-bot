# Backtest, last 730 days (run 2026-12-05 20:39 UTC)

Assumes every resting NO order filled at our price (optimistic) and also shows paying the ask (pessimistic). Weather and sports show the plain rule; the live engine adds forecast and sharp odds checks on top.

Coverage: 8 part(s); markets not replayed because a slice ran out of time: 0, replay errors: 0.

Run: `{"commit": "42f62c2", "data_version": "bt-v2", "from_days_ago": 730, "run": "47559320040", "settings": {"BT_ALL": "0", "BT_DAYS": "730", "BT_LONG": "0", "BT_MAKERFEE": "0", "BT_MVE": "0", "BT_PARTS": "8", "BT_RULES": "{\"sports\": {\"yes\": [50, 70], \"cutoff_h\": 3, \"max_days\": 3}, \"_sports_all\": true}", "BT_TO": "365", "BT_TRADES": "1", "BT_WIDE": "0"}, "to_days_ago": 365}`  
Rows: 4544 picks replayed, 4544 under today's rules.


### What today's rules would have pick

| type | picks | NO won | avg NO price | profit per $1 staked (maker) | if paid the ask |
|---|---|---|---|---|---|
| elections | 43 | 37% | 44c | -14.6% | -19.9% |
| financial | 302 | 86% | 83c | +4.1% | +0.5% |
| politics | 253 | 41% | 50c | -18.1% | -22.6% |
| sports | 1303 | 42% | 42c | -0.4% | -7.6% |
| weather | 2643 | 63% | 64c | -1.0% | -7.9% |
| ALL | 4544 | 57% | 58c | -1.3% | -7.8% |

### Month by month (live rules)

| month | picks | NO won | profit per $1 (maker) | if paid the ask |
|---|---|---|---|---|
| 2024-11 | 4 | 75% | +4.9% | +1.0% |
| 2024-12 | 244 | 71% | +2.5% | -3.4% |
| 2025-01 | 341 | 59% | -4.8% | -10.8% |
| 2025-02 | 265 | 66% | -0.1% | -6.1% |
| 2025-03 | 308 | 59% | -1.6% | -8.3% |
| 2025-04 | 277 | 64% | -1.4% | -7.7% |
| 2025-05 | 308 | 60% | -1.7% | -8.1% |
| 2025-06 | 333 | 61% | +1.3% | -5.2% |
| 2025-07 | 332 | 61% | +3.9% | -3.3% |
| 2025-08 | 307 | 56% | -6.7% | -13.1% |
| 2025-09 | 327 | 58% | +0.4% | -6.5% |
| 2025-10 | 477 | 50% | -6.3% | -12.6% |
| 2025-11 | 892 | 48% | -0.8% | -7.5% |
| 2025-12 | 129 | 48% | +0.2% | -6.8% |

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
 "series_ours": 94232,
 "listed_markets": 0,
 "listed_from_cache": 22296,
 "listed_historical_markets": 41672,
 "low_volume": 20549,
 "settled_markets": 42992,
 "too_short_lived": 773,
 "type_other": 62,
 "type_skip": 37,
 "replayed": 42108,
 "batched": 0,
 "no_history": 1285,
 "never_qualified": 27618,
 "pick": 13205,
 "cache_markets": 191049,
 "type_econ_release": 12
}
```
