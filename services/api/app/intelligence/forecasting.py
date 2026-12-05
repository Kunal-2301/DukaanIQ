"""Demand forecasting engine (pure pandas/numpy, no database access; fully unit-testable).

Panel contract: DataFrame with columns
  series (str)  date (datetime64, daily)  y (float >= 0)  [price (float)]  [stockout (bool)]
Events contract: DataFrame with columns event_type, start_date, end_date, intensity.

Design:
* Baselines: historical mean, seasonal naive (last week), moving averages, same-weekday 4-week mean, additive
  Holt-Winters exponential smoothing with weekly seasonality.
* ML: one *global* gradient-boosting model across all series of a shop (CatBoost / LightGBM / sklearn
  HistGradientBoosting). The target is normalised by each series' recent level so that one model can learn shared
  weekly/event patterns across items of very different volumes.
* Direct multi-horizon strategy with a *gap*: the "h7" model only uses information at least 7 days old, so it can
  forecast days 1..7 after the origin without recursion; the "h30" model uses information >= 30 days old for days
  8..30. This makes leakage structurally impossible: in backtests every value after the fold origin is masked.
* Rolling-origin backtesting (no random splits), WAPE/MAE/RMSE/bias, model selection on backtest WAPE,
  empirical prediction intervals from backtest residuals.
* Event features (wedding season, festivals...) are *candidates*: they are kept only if an ablation backtest shows
  they improve accuracy for this shop.
* Days where the item was out of stock are treated as censored demand: excluded from training targets and scoring.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

MIN_DAYS_BASELINE = 14
MIN_DAYS_ML = 56
MIN_DAYS_H30 = 120
INTERVAL_Q = (0.1, 0.9)  # 80% interval


# --------------------------------------------------------------------------------------------- metrics
def metrics(y: np.ndarray, yhat: np.ndarray) -> dict:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    if len(y) == 0:
        return {"wape": None, "mae": None, "rmse": None, "bias": None, "n": 0}
    s = np.abs(y).sum()
    return {
        "wape": float(np.abs(y - yhat).sum() / s) if s > 0 else None,
        "mae": float(np.abs(y - yhat).mean()),
        "rmse": float(math.sqrt(((y - yhat) ** 2).mean())),
        "bias": float((yhat - y).sum() / s) if s > 0 else None,
        "n": len(y),
    }


# --------------------------------------------------------------------------------------------- baselines
def _clean(hist: pd.Series, stockout: pd.Series | None) -> pd.Series:
    h = hist.astype(float)
    if stockout is not None and stockout.any():
        h = h.where(~stockout.reindex(h.index, fill_value=False))
        h = h.fillna(h.rolling(28, min_periods=1).mean())
    return h.fillna(0.0)


class Baseline:
    name = "baseline"

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        raise NotImplementedError


class HistoricalMean(Baseline):
    name = "historical_mean"

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        return np.full(len(dates), float(hist.iloc[-56:].mean()) if len(hist) else 0.0)


class SeasonalNaive(Baseline):
    name = "seasonal_naive_7"

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        if len(hist) < 7:
            return HistoricalMean().predict(hist, dates)
        last = hist.iloc[-7:]
        by_dow = {d.dayofweek: v for d, v in last.items()}
        return np.array([by_dow[d.dayofweek] for d in dates], float)


class MovingAverage(Baseline):
    def __init__(self, window: int):
        self.window = window
        self.name = f"moving_average_{window}"

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        return np.full(len(dates), float(hist.iloc[-self.window :].mean()) if len(hist) else 0.0)


class WeekdayMean(Baseline):
    name = "weekday_mean_4w"

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        recent = hist.iloc[-28:]
        if len(recent) < 14:
            return HistoricalMean().predict(hist, dates)
        by_dow = recent.groupby(recent.index.dayofweek).mean()
        fallback = float(recent.mean())
        return np.array([float(by_dow.get(d.dayofweek, fallback)) for d in dates], float)


class HoltWintersWeekly(Baseline):
    """Additive level + weekly seasonality (ETS(A,N,A)); smoothing parameters chosen by in-sample 1-step SSE."""

    name = "exp_smoothing_weekly"
    GRID = [(a, g) for a in (0.05, 0.1, 0.2, 0.35, 0.5) for g in (0.05, 0.15, 0.3)]

    @staticmethod
    def _run(y: np.ndarray, dows: np.ndarray, alpha: float, gamma: float) -> tuple[float, np.ndarray, float]:
        level = y[:7].mean()
        season = np.zeros(7)
        for v, d in zip(y[:7], dows[:7], strict=True):
            season[d] = v - level
        sse = 0.0
        for t in range(7, len(y)):
            d = dows[t]
            pred = level + season[d]
            if t >= 14:
                sse += (y[t] - pred) ** 2
            new_level = alpha * (y[t] - season[d]) + (1 - alpha) * level
            season[d] = gamma * (y[t] - new_level) + (1 - gamma) * season[d]
            level = new_level
        return level, season, sse

    def predict(self, hist: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
        if len(hist) < 21:
            return WeekdayMean().predict(hist, dates)
        h = hist.iloc[-182:]
        y, dows = h.to_numpy(float), h.index.dayofweek.to_numpy()
        best = min(self.GRID, key=lambda p: self._run(y, dows, *p)[2])
        level, season, _ = self._run(y, dows, *best)
        return np.clip(np.array([level + season[d.dayofweek] for d in dates]), 0, None)


def baselines() -> list[Baseline]:
    return [HistoricalMean(), SeasonalNaive(), MovingAverage(7), MovingAverage(28), WeekdayMean(), HoltWintersWeekly()]


# --------------------------------------------------------------------------------------------- features
def calendar_features(dates: pd.Series) -> pd.DataFrame:
    d = pd.to_datetime(dates)
    dom = d.dt.day
    return pd.DataFrame(
        {
            "dow": d.dt.dayofweek,
            "is_weekend": (d.dt.dayofweek >= 5).astype(int),
            "month": d.dt.month,
            "dom": dom,
            "salary_window": ((dom <= 5) | (dom >= 28)).astype(int),
        },
        index=dates.index,
    )


def event_types(events: pd.DataFrame | None) -> list[str]:
    if events is None or events.empty:
        return []
    return sorted(events["event_type"].unique())


def event_features(dates: pd.Series, events: pd.DataFrame | None) -> pd.DataFrame:
    out = pd.DataFrame(index=dates.index)
    d = pd.to_datetime(dates)
    if events is None:
        return out
    for et in event_types(events):
        col = np.zeros(len(d))
        for _, e in events[events["event_type"] == et].iterrows():
            m = ((d >= pd.Timestamp(e["start_date"])) & (d <= pd.Timestamp(e["end_date"]))).to_numpy()
            col = np.maximum(col, m * float(e.get("intensity", 1) or 1))
        out[f"ev_{et}"] = col
    return out


def build_features(panel: pd.DataFrame, gap: int, events: pd.DataFrame | None, use_events: bool) -> pd.DataFrame:
    """Features for each (series, date) using only target values at least `gap` days old."""
    p = panel.sort_values(["series", "date"]).copy()
    if "stockout" not in p:
        p["stockout"] = False
    if "price" not in p:
        p["price"] = np.nan
    p["y_clean"] = p["y"].where(~p["stockout"].astype(bool))
    g = p.groupby("series", sort=False)["y_clean"]
    shifted = g.shift(gap)
    p["level"] = shifted.groupby(p["series"]).transform(lambda s: s.rolling(28, min_periods=14).mean())
    p["recent"] = shifted.groupby(p["series"]).transform(lambda s: s.rolling(7, min_periods=4).mean())
    first_lag = int(math.ceil(gap / 7) * 7)
    lags = [g.shift(first_lag + 7 * i) for i in range(4)]
    p["dow_mean"] = pd.concat(lags, axis=1).mean(axis=1)
    denom = p["level"] + 1.0
    p["dow_ratio"] = (p["dow_mean"] + 1.0) / denom
    p["trend"] = (p["recent"] + 1.0) / denom
    p["level_log"] = np.log1p(p["level"])
    med_price = p.groupby("series")["price"].transform(lambda s: s.rolling(56, min_periods=1).median())
    p["price_ratio"] = (p["price"] / med_price).fillna(1.0)
    p = p.join(calendar_features(p["date"]))
    if use_events:
        p = p.join(event_features(p["date"], events))
    p["target_norm"] = p["y_clean"] / denom
    return p


BASE_FEATURES = [
    "series",
    "dow",
    "is_weekend",
    "month",
    "dom",
    "salary_window",
    "dow_ratio",
    "trend",
    "level_log",
    "price_ratio",
]


def feature_columns(feat: pd.DataFrame, use_events: bool) -> list[str]:
    return BASE_FEATURES + ([c for c in feat.columns if c.startswith("ev_")] if use_events else [])


# --------------------------------------------------------------------------------------------- ML models
def available_algorithms() -> dict[str, str | None]:
    """name -> None if usable, else reason it is unavailable (reported honestly in model comparison)."""
    out: dict[str, str | None] = {"hist_gradient_boosting": None}
    try:
        import catboost  # noqa: F401

        out["catboost"] = None
    except Exception as e:  # pragma: no cover - environment dependent
        out["catboost"] = f"not installed ({type(e).__name__})"
    try:
        import lightgbm  # noqa: F401

        out["lightgbm"] = None
    except Exception as e:  # pragma: no cover - environment dependent (macOS needs libomp)
        out["lightgbm"] = f"unavailable ({type(e).__name__})"
    return out


class GlobalModel:
    def __init__(self, algorithm: str, seed: int = 7):
        self.algorithm, self.seed = algorithm, seed
        self.model: Any = None
        self.columns: list[str] = []
        self.categories: list[str] = []

    def _X(self, df: pd.DataFrame) -> pd.DataFrame:
        X = df[self.columns].copy()
        if self.algorithm == "catboost":
            X["series"] = X["series"].astype(str)
        else:
            X["series"] = pd.Categorical(X["series"].astype(str), categories=self.categories).codes
        return X

    def fit(self, train: pd.DataFrame, columns: list[str]) -> GlobalModel:
        self.columns = columns
        self.categories = sorted(train["series"].astype(str).unique())
        X, y = self._X(train), train["target_norm"].to_numpy(float)
        if self.algorithm == "catboost":
            from catboost import CatBoostRegressor

            self.model = CatBoostRegressor(
                iterations=300,
                depth=6,
                learning_rate=0.08,
                loss_function="RMSE",
                random_seed=self.seed,
                verbose=False,
                allow_writing_files=False,
                thread_count=2,
            )
            self.model.fit(X, y, cat_features=["series"])
        elif self.algorithm == "lightgbm":
            import lightgbm as lgb

            self.model = lgb.LGBMRegressor(
                n_estimators=300, learning_rate=0.05, num_leaves=31, random_state=self.seed, verbose=-1
            )
            self.model.fit(X, y, categorical_feature=["series"])
        else:
            from sklearn.ensemble import HistGradientBoostingRegressor
            from threadpoolctl import threadpool_limits

            cat_mask = [c == "series" for c in columns]
            self.model = HistGradientBoostingRegressor(
                max_iter=200, learning_rate=0.08, random_state=self.seed, categorical_features=cat_mask
            )
            with threadpool_limits(2):  # avoids OpenMP oversubscription (6x slower on small data otherwise)
                self.model.fit(X, y)
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        assert self.model is not None
        from threadpoolctl import threadpool_limits

        with threadpool_limits(2):
            pred = np.clip(self.model.predict(self._X(df)), 0, None)
        return pred * (df["level"].to_numpy(float) + 1.0)

    def importances(self) -> dict[str, float]:
        imp = getattr(self.model, "feature_importances_", None)
        if imp is None and self.algorithm == "catboost":
            imp = self.model.get_feature_importance()
        if imp is None:
            return {}
        total = float(np.sum(imp)) or 1.0
        return {c: round(float(v) / total, 4) for c, v in zip(self.columns, imp, strict=True)}


# --------------------------------------------------------------------------------------------- backtesting
@dataclass
class Bucket:
    name: str
    first_h: int
    last_h: int
    gap: int


H7 = Bucket("h7", 1, 7, 7)
H30 = Bucket("h30", 8, 30, 30)


def _series_hist(panel: pd.DataFrame, series: str, origin: pd.Timestamp) -> pd.Series:
    s = panel[(panel["series"] == series) & (panel["date"] <= origin)].set_index("date")
    return _clean(s["y"], s["stockout"].astype(bool) if "stockout" in s else None)


@dataclass
class FoldResult:
    y: list[float] = field(default_factory=list)
    yhat: list[float] = field(default_factory=list)
    level: list[float] = field(default_factory=list)
    per_fold: list[dict] = field(default_factory=list)


def backtest(
    panel: pd.DataFrame,
    events: pd.DataFrame | None,
    bucket: Bucket,
    n_folds: int,
    ml_algorithms: list[str],
    use_events_variants: tuple[bool, ...] = (False,),
) -> dict[str, FoldResult]:
    """Rolling-origin evaluation. Returns results keyed by algorithm name (ML variants suffixed '+events')."""
    if "stockout" not in panel:
        panel = panel.assign(stockout=False)
    last = panel["date"].max()
    step = bucket.last_h - bucket.first_h + 1
    origins = [last - pd.Timedelta(days=bucket.last_h + step * k) for k in range(n_folds)][::-1]
    results: dict[str, FoldResult] = {}
    series_list = sorted(panel["series"].unique())
    for fold, origin in enumerate(origins):
        test_dates = pd.date_range(origin + pd.Timedelta(days=bucket.first_h), origin + pd.Timedelta(days=bucket.last_h))
        truth = panel[panel["date"].isin(test_dates)].set_index(["series", "date"])
        scored = truth[~truth["stockout"].astype(bool)]
        # baselines
        for b in baselines():
            fr = results.setdefault(b.name, FoldResult())
            ys, yh = [], []
            for s in series_list:
                hist = _series_hist(panel, s, origin)
                if len(hist) < 7:
                    continue
                pred = dict(zip(test_dates, b.predict(hist, test_dates), strict=True))
                for d in test_dates:
                    if (s, d) in scored.index:
                        ys.append(float(scored.loc[(s, d), "y"]))
                        yh.append(float(pred[d]))
                        fr.level.append(float(hist.iloc[-28:].mean()))
            fr.y += ys
            fr.yhat += yh
            fr.per_fold.append({"fold": fold, "origin": origin.date().isoformat(), **metrics(np.array(ys), np.array(yh))})
        # global ML: mask everything after origin, so features cannot see the test period
        masked = panel.copy()
        masked.loc[masked["date"] > origin, "y"] = np.nan
        for use_events in use_events_variants:
            feat = build_features(masked, bucket.gap, events, use_events)
            cols = feature_columns(feat, use_events)
            train = feat[(feat["date"] <= origin)].dropna(subset=["target_norm", "level", "dow_mean", "recent"])
            test = feat[feat["date"].isin(test_dates)].dropna(subset=["level", "dow_mean", "recent"])
            test = test.set_index(["series", "date"])
            test = test[test.index.isin(scored.index)].reset_index()
            if len(train) < 100 or test.empty:
                continue
            for algo in ml_algorithms:
                name = algo + ("+events" if use_events else "")
                fr = results.setdefault(name, FoldResult())
                model = GlobalModel(algo).fit(train, cols)
                yh_ml = model.predict(test)
                ys = scored.loc[list(zip(test["series"], test["date"], strict=True)), "y"].to_numpy(float)
                fr.y += list(ys)
                fr.yhat += list(yh_ml)
                fr.level += list(test["level"].to_numpy(float))
                fr.per_fold.append({"fold": fold, "origin": origin.date().isoformat(), **metrics(ys, yh_ml)})
    return results


def summarise(results: dict[str, FoldResult]) -> dict[str, dict]:
    out = {}
    for name, fr in results.items():
        m = metrics(np.array(fr.y), np.array(fr.yhat))
        out[name] = {**m, "folds": len(fr.per_fold), "per_fold": fr.per_fold}
    return out


def ablation_decision(summary: dict[str, dict], algo: str, min_rel_gain: float = 0.02) -> dict:
    """Keep event features only if they improve backtest WAPE by >= 2% relative and in at least half the folds."""
    base, ev = summary.get(algo), summary.get(algo + "+events")
    if not base or not ev or base["wape"] is None or ev["wape"] is None:
        return {"decision": "insufficient_data"}
    gain = (base["wape"] - ev["wape"]) / base["wape"] if base["wape"] else 0.0
    wins = sum(
        1
        for a, b in zip(base["per_fold"], ev["per_fold"], strict=False)
        if a["wape"] is not None and b["wape"] is not None and b["wape"] < a["wape"]
    )
    folds = min(len(base["per_fold"]), len(ev["per_fold"]))
    keep = gain >= min_rel_gain and wins * 2 >= folds
    return {
        "decision": "kept" if keep else "dropped",
        "wape_without": round(base["wape"], 4),
        "wape_with": round(ev["wape"], 4),
        "relative_gain": round(gain, 4),
        "folds_improved": wins,
        "folds": folds,
    }


# --------------------------------------------------------------------------------------------- event effects
def event_effects(daily_total: pd.Series, events: pd.DataFrame | None) -> list[dict]:
    """Descriptive association: average demand on event days vs the same weekdays within +/-4 weeks without
    events. This is correlation, not proof of causation."""
    out: list[dict] = []
    if events is None or events.empty or daily_total.empty:
        return out
    feats = event_features(pd.Series(daily_total.index, index=daily_total.index), events)
    any_event = (feats > 0).any(axis=1) if not feats.empty else pd.Series(False, index=daily_total.index)
    for et in event_types(events):
        col = feats.get(f"ev_{et}")
        if col is None:
            continue
        ev_days = daily_total.index[col.to_numpy() > 0]
        if len(ev_days) == 0:
            out.append({"event_type": et, "event_days": 0, "note": "No sales history overlaps these events yet."})
            continue
        ratios, ev_vals, ctl_vals = [], [], []
        for d in ev_days:
            ctl = [d + pd.Timedelta(days=7 * k) for k in (-4, -3, -2, -1, 1, 2, 3, 4)]
            ctl = [c for c in ctl if c in daily_total.index and not any_event.get(c, False)]
            if len(ctl) < 2:
                continue
            c_mean = float(daily_total.loc[ctl].mean())
            ev_vals.append(float(daily_total.loc[d]))
            ctl_vals.append(c_mean)
            if c_mean > 0:
                ratios.append(float(daily_total.loc[d]) / c_mean)
        if len(ratios) < 3:
            out.append(
                {
                    "event_type": et,
                    "event_days": len(ev_days),
                    "comparable_days": len(ratios),
                    "note": "Too few comparable days to estimate an effect.",
                }
            )
            continue
        r = np.array(ratios)
        se = r.std(ddof=1) / math.sqrt(len(r))
        out.append(
            {
                "event_type": et,
                "event_days": len(ev_days),
                "comparable_days": len(r),
                "avg_on_event_days": round(float(np.mean(ev_vals)), 2),
                "avg_on_comparable_days": round(float(np.mean(ctl_vals)), 2),
                "change_pct": round((float(r.mean()) - 1) * 100, 1),
                "ci95_pct": [
                    round(float(r.mean() - 1.96 * se - 1) * 100, 1),
                    round(float(r.mean() + 1.96 * se - 1) * 100, 1),
                ],
                "note": "Association only: other factors on these days may explain the difference.",
            }
        )
    return out


# --------------------------------------------------------------------------------------------- main entry
@dataclass
class ForecastResult:
    sufficiency: str
    history_days: int
    predictions: pd.DataFrame  # series, date, yhat, lower, upper, method, confidence
    evaluations: dict[str, dict[str, dict]]  # bucket -> algorithm -> summary
    selected: dict[str, str]
    feature_decisions: dict[str, dict]
    importances: dict[str, dict[str, float]]
    warnings: list[str]
    models: dict[str, GlobalModel]
    skipped: dict[str, str] = field(default_factory=dict)  # optional algorithm -> why it could not run (operator info)


def _confidence(wape: float | None, sufficiency: str) -> str:
    if wape is None:
        return "low"
    c = "high" if wape < 0.2 else "medium" if wape < 0.4 else "low"
    return "medium" if c == "high" and sufficiency != "sufficient" else c


def _interval(fr: FoldResult | None, yhat: np.ndarray, level: np.ndarray) -> tuple[np.ndarray | None, np.ndarray | None]:
    if fr is None or len(fr.y) < 20:
        return None, None
    rel = (np.array(fr.y) - np.array(fr.yhat)) / (np.array(fr.level) + 1.0)
    lo, hi = np.quantile(rel, INTERVAL_Q)
    return np.clip(yhat + lo * (level + 1.0), 0, None), np.clip(yhat + hi * (level + 1.0), 0, None)


def forecast(
    panel: pd.DataFrame,
    events: pd.DataFrame | None = None,
    horizon: int = 30,
    ml_algorithms: list[str] | None = None,
    folds: int = 4,
    progress: Callable[[str], None] | None = None,
) -> ForecastResult:
    panel = panel.copy()
    panel["date"] = pd.to_datetime(panel["date"])
    if "stockout" not in panel:
        panel["stockout"] = False
    origin = panel["date"].max()
    days = int((origin - panel["date"].min()).days) + 1
    warnings: list[str] = []
    if days < MIN_DAYS_BASELINE:
        return ForecastResult("cold_start", days, pd.DataFrame(), {}, {}, {}, {}, ["Less than 14 days of sales."], {})
    sufficiency = "sufficient" if days >= MIN_DAYS_ML else "limited"
    avail = available_algorithms()
    algos = [
        a
        for a in (ml_algorithms if ml_algorithms is not None else ["catboost", "lightgbm", "hist_gradient_boosting"])
        if avail.get(a) is None
    ]
    # an optional library missing on this server is operator information, not a caveat about the forecast itself
    skipped = {a: why for a, why in avail.items() if why and (ml_algorithms is None or a in ml_algorithms)}
    if sufficiency != "sufficient":
        algos = []
        warnings.append(f"Only {days} days of history: using statistical baselines only (ML needs {MIN_DAYS_ML}+).")
    has_events = (
        events is not None
        and not events.empty
        and bool((event_features(panel["date"].drop_duplicates(), events) > 0).to_numpy().sum() >= 3)
    )
    variants = (False, True) if (algos and has_events) else (False,)

    evaluations: dict[str, dict[str, dict]] = {}
    selected: dict[str, str] = {}
    decisions: dict[str, dict] = {}
    raw: dict[str, dict[str, FoldResult]] = {}
    buckets = [H7] + ([H30] if horizon > 7 and days >= MIN_DAYS_H30 else [])
    for b in buckets:
        n_folds = max(1, min(folds if b is H7 else 2, (days - 42) // (b.last_h - b.first_h + 1)))
        if progress:
            progress(f"backtesting {b.name} with {n_folds} folds")
        res = backtest(panel, events, b, n_folds, algos, variants)
        raw[b.name] = res
        summ = summarise(res)
        evaluations[b.name] = summ
        if b is H7 and len(variants) == 2:
            best_plain = min(
                (a for a in algos if a in summ and summ[a]["wape"] is not None), key=lambda a: summ[a]["wape"], default=None
            )
            if best_plain:
                d = ablation_decision(summ, best_plain)
                for et in event_types(events):
                    decisions[f"event:{et}"] = {**d, "algorithm": best_plain}
        candidates = {k: v for k, v in summ.items() if v["wape"] is not None}
        if not candidates:
            continue
        if any(k.endswith("+events") for k in candidates):
            keep_events = any(v.get("decision") == "kept" for v in decisions.values())
            candidates = {
                k: v for k, v in candidates.items() if k.split("+")[0] not in algos or k.endswith("+events") == keep_events
            }
        selected[b.name] = min(candidates, key=lambda k: candidates[k]["wape"])
    if events is not None and not events.empty and not decisions:
        for et in event_types(events):
            decisions[f"event:{et}"] = {
                "decision": "insufficient_data",
                "reason": "Not enough history overlapping events, or ML not yet enabled.",
            }

    # final fit + predict
    preds: list[pd.DataFrame] = []
    models: dict[str, GlobalModel] = {}
    importances: dict[str, dict[str, float]] = {}
    series_list = sorted(panel["series"].unique())
    future_all = pd.date_range(origin + pd.Timedelta(days=1), origin + pd.Timedelta(days=horizon))
    for b in [H7, H30]:
        dates = future_all[
            (future_all >= origin + pd.Timedelta(days=b.first_h)) & (future_all <= origin + pd.Timedelta(days=b.last_h))
        ]
        if len(dates) == 0:
            continue
        sel = selected.get(b.name) or selected.get("h7") or "weekday_mean_4w"
        if b.name not in selected and sel.split("+")[0] in algos:
            # no h30 evaluation and the h7 winner is ML (cannot see 30 days ahead): use best h7 baseline instead
            base_summ = {
                k: v for k, v in evaluations.get("h7", {}).items() if k.split("+")[0] not in algos and v["wape"] is not None
            }
            sel = min(base_summ, key=lambda k: base_summ[k]["wape"]) if base_summ else "weekday_mean_4w"
            warnings.append(f"Days {b.first_h}-{b.last_h} use {sel}: not enough history to evaluate long-range ML.")
        chosen_summ = evaluations.get(b.name, {}).get(sel) or evaluations.get("h7", {}).get(sel)
        fr = raw.get(b.name, {}).get(sel) or raw.get("h7", {}).get(sel)
        conf = _confidence(chosen_summ["wape"] if chosen_summ else None, sufficiency)
        algo, use_events = sel.split("+")[0], sel.endswith("+events")
        if algo in algos:
            ext = pd.DataFrame([(s, d) for s in series_list for d in dates], columns=["series", "date"])
            last_price = panel.sort_values("date").groupby("series")["price"].last() if "price" in panel else None
            ext["y"] = np.nan
            ext["stockout"] = False
            ext["price"] = ext["series"].map(last_price) if last_price is not None else np.nan
            full = pd.concat([panel, ext], ignore_index=True)
            feat = build_features(full, b.gap, events, use_events)
            cols = feature_columns(feat, use_events)
            train = feat[feat["date"] <= origin].dropna(subset=["target_norm", "level", "dow_mean", "recent"])
            model = GlobalModel(algo).fit(train, cols)
            models[b.name] = model
            importances[b.name] = model.importances()
            fut = feat[feat["date"].isin(dates)].copy()
            fut[["level", "dow_mean", "recent"]] = fut[["level", "dow_mean", "recent"]].fillna(0.0)
            fut["dow_ratio"] = fut["dow_ratio"].fillna(1.0)
            fut["trend"] = fut["trend"].fillna(1.0)
            fut["level_log"] = fut["level_log"].fillna(0.0)
            yhat = model.predict(fut)
            lo, hi = _interval(fr, yhat, fut["level"].to_numpy(float))
            preds.append(
                pd.DataFrame(
                    {
                        "series": fut["series"].to_numpy(),
                        "date": fut["date"].to_numpy(),
                        "yhat": yhat,
                        "lower": lo,
                        "upper": hi,
                        "method": sel,
                        "confidence": conf,
                    }
                )
            )
        else:
            b_obj = next(x for x in baselines() if x.name == sel)
            for s in series_list:
                hist = _series_hist(panel, s, origin)
                yhat = b_obj.predict(hist, dates)
                level = np.full(len(dates), float(hist.iloc[-28:].mean()) if len(hist) else 0.0)
                lo, hi = _interval(fr, yhat, level)
                preds.append(
                    pd.DataFrame(
                        {
                            "series": s,
                            "date": dates,
                            "yhat": yhat,
                            "lower": lo,
                            "upper": hi,
                            "method": sel,
                            "confidence": conf,
                        }
                    )
                )
    out = pd.concat(preds, ignore_index=True) if preds else pd.DataFrame()
    return ForecastResult(sufficiency, days, out, evaluations, selected, decisions, importances, warnings, models, skipped)


def hourly_profile(hourly: pd.DataFrame, weeks: int = 8) -> pd.DataFrame:
    """Share of a day's demand by (weekday, hour) from the last `weeks` weeks. Input columns: date, hour, y."""
    h = hourly.copy()
    h["date"] = pd.to_datetime(h["date"])
    h = h[h["date"] > h["date"].max() - pd.Timedelta(weeks=weeks)]
    h["dow"] = h["date"].dt.dayofweek
    tot = h.groupby(["dow", "hour"])["y"].sum()
    day = h.groupby("dow")["y"].sum()
    share = (tot / day.reindex(tot.index.get_level_values(0)).to_numpy()).rename("share").reset_index()
    return share
