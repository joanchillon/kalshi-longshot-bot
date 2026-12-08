# Scorecard: the engine's estimates vs results

132 markets pick since logging began, 68 settled.

| Kind | Settled | NO won | Price said NO wins | Profit per $1 | Brier market | Brier model |
|---|---|---|---|---|---|---|
| cheap NO band | 12 | 25% | 23% | +128% | 0.231 |  |
| sports favorite | 35 | 23% | 40% | -35% | 0.205 |  |
| weather middle | 8 | 75% | 48% | +74% | 0.237 | 0.279 (6) |
| weather tail | 13 | 92% | 97% | -4% | 0.074 |  |

Model calibration (weather): when the model said YES had this chance, how often YES happened

| Model YES chance | Picks | YES happened |
|---|---|---|
| 0-10% | 3 | 67% |
| 10-20% | 3 | 0% |

Brier score: average squared miss of a probability (0 = perfect, 0.25 = coin flip). The model is useful where its Brier is below the market's.
