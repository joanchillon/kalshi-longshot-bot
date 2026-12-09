# Scorecard: the engine's estimates vs results

136 markets pick since logging began, 76 settled.

| Kind | Settled | NO won | Price said NO wins | Profit per $1 | Brier market | Brier model |
|---|---|---|---|---|---|---|
| cheap NO band | 13 | 23% | 24% | +126% | 0.226 |  |
| sports favorite | 35 | 23% | 40% | -35% | 0.205 |  |
| weather middle | 8 | 75% | 48% | +74% | 0.237 | 0.279 (6) |
| weather tail | 20 | 95% | 97% | -2% | 0.049 |  |

Model calibration (weather): when the model said YES had this chance, how often YES happened

| Model YES chance | Picks | YES happened |
|---|---|---|
| 0-10% | 3 | 67% |
| 10-20% | 3 | 0% |

Brier score: average squared miss of a probability (0 = perfect, 0.25 = coin flip). The model is useful where its Brier is below the market's.
