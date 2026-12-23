# Backtest results (every forecast scored on 14 unseen days)

## App seed data (10 products, 90 days)

| Method | MAE | RMSE | 14-day total accuracy % | ms/call | windows |
|---|---|---|---|---|---|
| Moving Average (7-day) | 0.671 | 0.834 | 65.6 | 0.037 | 30 |
| Weekday Average (4 wk) | 0.548 | 0.724 | 79.11 | 0.086 | 30 |
| Level x Season baseline | 0.53 | 0.685 | 79.147 | 0.317 | 30 |
| ML Regression (Ridge) | 0.551 | 0.708 | 74.22 | 2.726 | 30 |

## Unseen synthetic data (20 series, 240 days, different weekday patterns)

| Method | MAE | RMSE | 14-day total accuracy % | ms/call | windows |
|---|---|---|---|---|---|
| Moving Average (7-day) | 1.009 | 1.206 | 78.354 | 0.039 | 80 |
| Weekday Average (4 wk) | 0.779 | 0.959 | 81.081 | 0.092 | 80 |
| Level x Season baseline | 0.749 | 0.909 | 81.084 | 0.429 | 80 |
| ML Regression (Ridge) | 0.748 | 0.909 | 80.945 | 13.322 | 80 |
| Best possible (true expected sales) | 0.717 | 0.858 | 84.647 |  | 80 |
