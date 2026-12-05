# Forecasting, analytics and recommendations

Code: `services/api/app/intelligence/`. The forecasting engine (`forecasting.py`) is pure pandas/numpy with no
database access, so every rule below is unit-tested on labelled synthetic data (`tests/test_intelligence*.py`).
`pipeline.py` loads a store's history and stores results; `engine.py` turns results into recommendations.

## Principles

* **Beat the baselines or don't ship.** A machine-learning model is used for a shop only if it beats simple
  baselines on that shop's own backtests.
* **No leakage.** Backtests are rolling-origin (never random splits); features are built so that nothing after the
  forecast origin can reach the model (see the gap strategy below).
* **Say how sure we are.** Every forecast has an 80% interval, a confidence level and a data-sufficiency label.
  Forecasts are labelled as estimates.
* **Synthetic data proves mechanics, not accuracy.** A run on demo data is marked `synthetic` (or `mixed`), and its
  evaluations say "not evidence of real-world accuracy".
* **Suggestions need approval.** Nothing the engine produces changes prices, orders or promotions by itself.

## Data preparation

* Daily quantity per product and store from sale lines (returns attributed to the original sale), with price and a
  stockout flag per day.
* **Stockout days are censored demand**: a day when the item was out of stock says nothing about demand, so it is
  left out of training targets and of scoring.
* A data-quality layer runs first (duplicate bills, missing costs, negative stock, ledger mismatches, timestamp
  anomalies, unexplained no-sales days, unusual values …) and gives the store a score; problems become
  recommendations of type `data_quality`.

## Models

| Family | Models |
|---|---|
| Baselines | historical mean, seasonal naive (same day last week), moving average 7 and 28 days, same-weekday 4-week mean, Holt-Winters with weekly seasonality |
| Global ML | one gradient-boosting model per shop across all its items: CatBoost, LightGBM or scikit-learn HistGradientBoosting (whichever are installed). The target is scaled by each item's recent level, so one model learns weekly and event patterns shared by items of very different volume. |

**Direct multi-horizon with a gap.** The `h7` model only sees information at least 7 days old and forecasts days
1–7; the `h30` model only sees information at least 30 days old and forecasts days 8–30. No recursion, and in
backtests every value after the fold origin is masked, so leakage is impossible by construction.

**Selection.** Rolling-origin backtests (up to 4 folds for `h7`, 2 for `h30`) score every candidate with WAPE, MAE,
RMSE and bias over all the shop's items; the best by WAPE is chosen for each horizon. Intervals come from the chosen model's backtest residuals (10th–90th
percentile).

**History needed.**

| Days of history | What runs |
|---|---|
| < 14 | Cold start: no statistical forecast. If the owner entered expected daily sales, those are used, blended with early actuals (actuals reach 100% weight at 14 days). |
| 14–55 | Baselines only ("limited" sufficiency). |
| 56+ | Baselines and ML. The 30-day ML horizon needs 120+ days. |

**Confidence**: high if backtest WAPE < 20% (only with sufficient history), medium below 40%, otherwise low.

**Events** (festivals, wedding season, salary days … from the business's event calendar) are candidate features.
They are kept for a shop only if an ablation backtest shows at least a 2% relative WAPE improvement. Event effects
are also reported descriptively, with confidence intervals and the label "association, not causation".

## Other analyses

| Module | What it does |
|---|---|
| `basket.py` | Apriori up to 3 items: support, confidence, lift, frequency, basket value, combined margin |
| `replenishment.py` | Reorder quantity = demand over lead time + review period + safety stock (service level) − on hand − open POs; MOQ and pack rounding, shelf-life and max-stock caps, budget allocation by urgency, a written explanation per item |
| `pricing.py` | GST-aware what-if for a price change: contribution per unit and margin; price elasticity estimated only when the item's own price really varied (log-log regression with weekday controls, \|t\| ≥ 2), otherwise clearly labelled assumption scenarios and the break-even volume change |
| `offers.py` | Combo offers from basket rules (with cannibalisation and break-even uplift, only when plausible), expiry clearance (forecast vs remaining batch), dead stock, happy hours for food businesses with 8+ weeks of data |
| `risk.py` | Declining revenue, margin squeeze, sales outside the forecast interval, cost increases, unusual expenses, repeated count discrepancies, excessive wastage, slow-moving stock, frequent stockouts, supplier delays |
| `recommendations.py` | Lifecycle (new → viewed → accepted/rejected/snoozed → applied → resolved/expired), feedback, de-duplication, 30-day cooldown after a rejection, at most 7 new alerts per run. Approving one creates a *draft* PO, a price change (with `prices.manage`) or a *draft* promotion. Price changes are followed up with a before/after comparison (14 whole days in the business's timezone on each side, the day of the change left out). |

## Running and "training"

There is no separate offline training step: each forecast run trains its models on the store's own history, then
stores the predictions, the evaluations and the model in the registry.

```bash
cd services/api
uv sync --extra ml                       # CatBoost, LightGBM, MLflow client (macOS: brew install libomp for LightGBM)

# on demand, for one store (permission forecasting.run):
curl -X POST $API/api/v1/intelligence/forecasts -H "Authorization: Bearer $TOKEN" -H "X-Store-Id: $STORE" \
     -H "Content-Type: application/json" -d '{"horizon_days": 30, "wait": true}'
# without "wait" the run is queued for the worker (unless JOBS_INLINE=true)

# nightly: the Celery beat job "nightly-intelligence" runs every entitled active store at 02:30 IST
uv run celery -A app.worker worker -B
```

* Results: `GET /intelligence/forecasts/latest`, `/forecasts/{run_id}/products`, `/categories`, `/ingredients`
  (recipe-exploded), `/hourly`; backtest results in `/forecasts/{run_id}/evaluations`; features and event ablation
  decisions in `/forecasts/{run_id}/features`.
* Models are versioned in the registry (`active` / `retired`), with artifacts saved with joblib under
  `MODEL_ARTIFACT_PATH`. Set `MLFLOW_TRACKING_URI` to also log each run to MLflow (the dev compose has an `ml`
  profile with an MLflow server).
* The ML worker image (`Dockerfile` target `ml`) includes CatBoost and LightGBM; the runtime image and local
  servers use scikit-learn's HistGradientBoosting.
* Gradient boosting runs under `threadpool_limits(2)`: OpenMP oversubscription made it about 6× slower.
* To try everything on realistic data: `uv run python -m app.scripts.seed_demo --reset` (runs data quality, a
  forecast and recommendations for each demo business).

## Not implemented

* Weather features (no verified weather provider is integrated).
* Uplift modelling or controlled experiments for promotions: promotion performance is observational.
* Hindi-specific evaluation of the AI assistant (see [AI_INTEGRATION.md](AI_INTEGRATION.md)).
