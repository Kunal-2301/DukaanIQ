"""Pure engine tests. All series here are SYNTHETIC and only validate the pipeline's mechanics (leakage, metrics,
selection, ablation); they say nothing about real-world accuracy."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from app.intelligence import basket, pricing
from app.intelligence import forecasting as fc

WEEKLY = np.array([0.8, 0.85, 0.9, 1.0, 1.1, 1.4, 1.5])


def synthetic_panel(
    days: int = 200,
    n: int = 6,
    effect: float = 1.0,
    seed: int = 1,
    event_windows=(("2026-04-20", "2026-05-20"), ("2026-06-10", "2026-06-25")),
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-01-01", periods=days)
    ev = np.zeros(days, bool)
    for a, b in event_windows:
        ev |= (dates >= a) & (dates <= b)
    rows = []
    for i in range(n):
        lam = rng.uniform(5, 40) * WEEKLY[dates.day_of_week] * np.where(ev, effect, 1.0)
        rows += [(f"p{i}", d, float(v), 50.0) for d, v in zip(dates, rng.poisson(lam), strict=True)]
    return pd.DataFrame(rows, columns=["series", "date", "y", "price"])


def events_df(event_type: str = "wedding_season", windows=(("2026-04-20", "2026-05-20"), ("2026-06-10", "2026-06-25"))):
    return pd.DataFrame([{"event_type": event_type, "start_date": a, "end_date": b, "intensity": 1} for a, b in windows])


def test_metrics_definitions():
    m = fc.metrics(np.array([10, 0, 10]), np.array([8, 1, 12]))
    assert m["wape"] == pytest.approx(5 / 20) and m["mae"] == pytest.approx(5 / 3)
    assert m["rmse"] == pytest.approx(np.sqrt((4 + 1 + 4) / 3)) and m["bias"] == pytest.approx(1 / 20)


def test_features_use_only_values_at_least_gap_days_old():
    p = synthetic_panel(days=90, n=2)
    origin = pd.Timestamp("2026-03-01")
    f1 = fc.build_features(p, 7, None, False)
    tampered = p.copy()
    tampered.loc[tampered["date"] > origin, "y"] = 10_000.0  # change everything after the origin
    f2 = fc.build_features(tampered, 7, None, False)
    test_days = pd.date_range(origin + pd.Timedelta(days=1), origin + pd.Timedelta(days=7))
    cols = ["level", "recent", "dow_mean", "dow_ratio", "trend"]
    a = f1[f1["date"].isin(test_days)][cols].to_numpy()
    b = f2[f2["date"].isin(test_days)][cols].to_numpy()
    assert np.allclose(a, b, equal_nan=True)  # features for the next 7 days cannot see post-origin values


def test_seasonal_naive_is_exact_on_pure_weekly_pattern():
    dates = pd.date_range("2026-01-05", periods=70)
    panel = pd.DataFrame({"series": "a", "date": dates, "y": (WEEKLY * 10)[dates.day_of_week]})
    res = fc.summarise(fc.backtest(panel, None, fc.H7, 3, []))
    assert res["seasonal_naive_7"]["wape"] == pytest.approx(0.0, abs=1e-9)
    assert res["historical_mean"]["wape"] > 0.1
    assert res["seasonal_naive_7"]["folds"] == 3


def test_stockout_days_are_excluded_from_scoring():
    dates = pd.date_range("2026-01-05", periods=70)
    panel = pd.DataFrame({"series": "a", "date": dates, "y": 10.0, "stockout": False})
    panel.loc[panel.index[-3:], ["y", "stockout"]] = [0.0, True]  # censored: true demand unknown
    res = fc.summarise(fc.backtest(panel, None, fc.H7, 1, []))
    assert res["moving_average_7"]["wape"] == pytest.approx(0.0) and res["moving_average_7"]["n"] == 4


def test_cold_start_and_limited_history():
    short = synthetic_panel(days=10, n=2)
    assert fc.forecast(short).sufficiency == "cold_start"
    limited = synthetic_panel(days=40, n=2)
    r = fc.forecast(limited, horizon=7)
    assert r.sufficiency == "limited" and all(
        "+" not in m and m in {b.name for b in fc.baselines()} for m in r.evaluations["h7"]
    )
    assert set(r.predictions["series"]) == {"p0", "p1"} and len(r.predictions) == 14


def test_event_feature_kept_only_when_it_helps():
    algos = ["hist_gradient_boosting"]
    real = fc.forecast(synthetic_panel(effect=1.5), events_df(), horizon=7, ml_algorithms=algos)
    assert real.feature_decisions["event:wedding_season"]["decision"] == "kept"
    # an event with no effect on demand must not be adopted
    fake = fc.forecast(synthetic_panel(effect=1.0, seed=3), events_df("local_event"), horizon=7, ml_algorithms=algos)
    assert fake.feature_decisions["event:local_event"]["decision"] == "dropped"
    eff = fc.event_effects(synthetic_panel(effect=1.5).groupby("date")["y"].sum(), events_df())
    assert 40 < eff[0]["change_pct"] < 60 and "Association" in eff[0]["note"]


def test_full_forecast_selects_by_backtest_and_has_intervals():
    r = fc.forecast(synthetic_panel(), events_df(), horizon=30, ml_algorithms=["hist_gradient_boosting"])
    assert r.sufficiency == "sufficient" and set(r.selected) == {"h7", "h30"}
    for bucket, sel in r.selected.items():
        best = min(v["wape"] for v in r.evaluations[bucket].values() if v["wape"] is not None)
        assert r.evaluations[bucket][sel]["wape"] >= best - 1e-12
    pred = r.predictions
    assert len(pred) == 6 * 30 and (pred["yhat"] >= 0).all()
    assert pred["lower"].notna().all() and (pred["lower"] <= pred["yhat"] + 1e-9).all()


def test_apriori_rules():
    baskets = [frozenset(b) for b in (["tea", "biscuit"],) * 30 + (["tea"],) * 20 + (["milk"],) * 50]
    rules = {(tuple(r["antecedent"]), r["consequent"][0]): r for r in basket.mine(baskets, 0.01, 5)}
    r = rules[(("tea",), "biscuit")]
    assert r["support"] == pytest.approx(0.30) and r["confidence"] == pytest.approx(30 / 50)
    assert r["lift"] == pytest.approx((30 / 50) / (30 / 100))
    assert (("tea",), "milk") not in rules  # never together


def test_elasticity_estimated_only_with_price_variation():
    rng = np.random.default_rng(5)
    start = dt.date(2026, 1, 1)
    rows = []
    for i in range(120):
        price = 100.0 if (i // 30) % 2 == 0 else 120.0
        q = max(1, rng.poisson(50 * (price / 100) ** -1.2))
        rows.append((start + dt.timedelta(days=i), q, q * price))
    est = pricing.estimate_elasticity(rows)
    assert est["status"] == "estimated" and -1.8 < est["elasticity"] < -0.6
    flat = [(d, q, q * 100.0) for d, q, _ in rows]
    assert pricing.estimate_elasticity(flat)["status"] == "insufficient_evidence"


def test_margin_restoring_price():
    from decimal import Decimal

    # cost 70 net, target 30% margin on net price -> net 100; incl. 5% GST -> 105
    assert pricing.margin_restoring_price(Decimal(70), Decimal(30), Decimal(5), True) == Decimal(105)
