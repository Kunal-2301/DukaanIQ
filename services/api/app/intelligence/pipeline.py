"""Database side of forecasting: load tenant-scoped panels, run the engine, persist runs / predictions / evaluations /
model registry / feature decisions. All queries run inside the caller's tenant session (RLS applies)."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import utcnow
from app.core.money import q4
from app.intelligence import forecasting as fc
from app.intelligence.models import DemandFeature, ForecastPrediction, ForecastRun, ModelEvaluation, ModelRecord
from app.organisations.models import BusinessEvent, Organisation, Store
from app.products.models import Product
from app.recipes import service as recipes
from app.sales.models import Sale, SaleItem

log = logging.getLogger(__name__)
HISTORY_DAYS = 365


def _local_day(col, tz: str):
    return func.date(func.timezone(tz, col))


def _range_ts(start: dt.date, end: dt.date, tz: str) -> tuple[dt.datetime, dt.datetime]:
    z = ZoneInfo(tz)
    return dt.datetime.combine(start, dt.time.min, z), dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, z)


def load_product_panel(db: Session, store: Store, start: dt.date, end: dt.date, tz: str) -> tuple[pd.DataFrame, float]:
    """Daily units sold per product (demand), average realised price, and end-of-day stockout flag."""
    s_ts, e_ts = _range_ts(start, end, tz)
    day = _local_day(Sale.sold_at, tz).label("day")
    rows = db.execute(
        select(
            SaleItem.product_id, day, func.sum(SaleItem.qty), func.sum(SaleItem.taxable_value), func.bool_and(Sale.is_demo)
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(Sale.store_id == store.id, Sale.status != "voided", Sale.sold_at >= s_ts, Sale.sold_at < e_ts)
        .group_by(SaleItem.product_id, day)
    ).all()
    if not rows:
        return pd.DataFrame(columns=["series", "date", "y", "price", "stockout"]), 0.0
    df = pd.DataFrame(rows, columns=["series", "date", "y", "value", "demo"])
    demo_share = float(df["demo"].mean())
    df["series"] = df["series"].astype(str)
    df["date"] = pd.to_datetime(df["date"])
    df["y"] = df["y"].astype(float)
    df["price"] = df["value"].astype(float) / df["y"].where(df["y"] > 0)
    frames = []
    end_ts = pd.Timestamp(end)
    for sid, g in df.groupby("series"):
        idx = pd.date_range(g["date"].min(), end_ts)  # a product's history starts at its first sale
        s = g.set_index("date").reindex(idx)
        s["series"] = sid
        s["y"] = s["y"].fillna(0.0)
        s["price"] = s["price"].ffill()
        frames.append(s.rename_axis("date").reset_index()[["series", "date", "y", "price"]])
    panel = pd.concat(frames, ignore_index=True)
    # end-of-day stock balance from the append-only ledger -> censored-demand flag
    bal = db.execute(
        text("""
        SELECT DISTINCT ON (product_id, d) product_id::text, d, balance_after FROM (
          SELECT product_id, date(timezone(:tz, occurred_at)) AS d, balance_after, occurred_at
          FROM stock_movements WHERE store_id = :sid AND occurred_at < :e) m
        ORDER BY product_id, d, occurred_at DESC"""),
        {"tz": tz, "sid": store.id, "e": e_ts},
    ).all()
    if bal:
        b = pd.DataFrame(bal, columns=["series", "date", "balance"])
        b["date"] = pd.to_datetime(b["date"])
        b["balance"] = b["balance"].astype(float)
        panel = panel.merge(b, on=["series", "date"], how="left")
        panel = panel.sort_values(["series", "date"])
        # carry the last known balance forward; balances before the first movement are unknown (not stockouts)
        panel["balance"] = panel.groupby("series")["balance"].ffill()
        first_known = b.groupby("series")["date"].min()
        prior = b.sort_values("date").groupby("series")["balance"].first()
        panel["balance"] = panel["balance"].fillna(
            panel["series"].map(prior).where(panel["date"] >= panel["series"].map(first_known))
        )
        panel["stockout"] = (panel["balance"] <= 0) & (panel["y"] == 0)
        panel = panel.drop(columns=["balance"])
    else:
        panel["stockout"] = False
    panel["stockout"] = panel["stockout"].fillna(False).astype(bool)
    return panel.reset_index(drop=True), demo_share


def load_revenue_panel(db: Session, store: Store, start: dt.date, end: dt.date, tz: str) -> pd.DataFrame:
    s_ts, e_ts = _range_ts(start, end, tz)
    day = _local_day(Sale.sold_at, tz).label("day")
    rows = db.execute(
        select(day, func.sum(Sale.taxable_value), func.count())
        .where(Sale.store_id == store.id, Sale.status != "voided", Sale.sold_at >= s_ts, Sale.sold_at < e_ts)
        .group_by(day)
    ).all()
    if not rows:
        return pd.DataFrame(columns=["series", "date", "y"])
    df = pd.DataFrame(rows, columns=["date", "net_sales", "bills"])
    df["date"] = pd.to_datetime(df["date"])
    idx = pd.date_range(df["date"].min(), pd.Timestamp(end))
    df = df.set_index("date").reindex(idx).fillna(0.0).rename_axis("date").reset_index()
    out = df.melt(id_vars="date", value_vars=["net_sales", "bills"], var_name="series", value_name="y")
    out["y"] = out["y"].astype(float)
    return out


def load_hourly(db: Session, store: Store, start: dt.date, end: dt.date, tz: str) -> pd.DataFrame:
    s_ts, e_ts = _range_ts(start, end, tz)
    local = func.timezone(tz, Sale.sold_at)
    rows = db.execute(
        select(func.date(local), func.extract("hour", local), func.sum(Sale.taxable_value))
        .where(Sale.store_id == store.id, Sale.status != "voided", Sale.sold_at >= s_ts, Sale.sold_at < e_ts)
        .group_by(func.date(local), func.extract("hour", local))
    ).all()
    return pd.DataFrame([(d, int(h), float(v)) for d, h, v in rows], columns=["date", "hour", "y"])


def load_events(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> pd.DataFrame:
    evs = db.scalars(
        select(BusinessEvent).where(
            BusinessEvent.org_id == org_id, (BusinessEvent.store_id == store_id) | BusinessEvent.store_id.is_(None)
        )
    )
    return pd.DataFrame(
        [
            {"event_type": e.event_type, "start_date": e.start_date, "end_date": e.end_date, "intensity": e.intensity}
            for e in evs
        ],
        columns=["event_type", "start_date", "end_date", "intensity"],
    )


def _cold_start(
    org: Organisation, panel: pd.DataFrame, rev: pd.DataFrame, origin: dt.date, horizon: int, days: int
) -> tuple[list[dict], list[str]]:
    """New shop: owner-entered expectations blended with whatever real data exists (weight grows with days)."""
    plan = org.planning_info or {}
    w = min(1.0, days / fc.MIN_DAYS_BASELINE)
    assumptions = [
        f"Fewer than {fc.MIN_DAYS_BASELINE} days of sales: forecast blends your own estimate "
        f"({round((1 - w) * 100)}%) with recent actual sales ({round(w * 100)}%)."
    ]
    dates = [origin + dt.timedelta(days=i) for i in range(1, horizon + 1)]
    out: list[dict] = []
    for target, key in (("net_sales", "expected_daily_sales"), ("bills", "expected_daily_bills")):
        owner = plan.get(key)
        actual = rev[rev["series"] == target]["y"].mean() if not rev.empty else None
        if owner is None and (actual is None or np.isnan(actual)):
            continue
        if owner is None:
            assumptions.append(f"No owner estimate for {target}; using the average of {days} day(s) only.")
        val = (w * float(actual) if actual is not None and not np.isnan(actual) else 0.0) + (
            (1 - w) * float(owner) if owner is not None else (1 - w) * float(actual or 0)
        )
        out += [
            {
                "target": target,
                "product_id": None,
                "date": d,
                "yhat": val,
                "lower": None,
                "upper": None,
                "method": "cold_start_blend",
                "confidence": "low",
            }
            for d in dates
        ]
    per_product = plan.get("expected_daily_qty") or {}
    means = panel.groupby("series")["y"].mean().to_dict() if not panel.empty else {}
    for pid in set(per_product) | set(means):
        owner = per_product.get(pid)
        actual = means.get(pid)
        val = (w * actual if actual is not None else 0.0) + (1 - w) * float(owner if owner is not None else actual or 0)
        out += [
            {
                "target": "product_qty",
                "product_id": pid,
                "date": d,
                "yhat": val,
                "lower": None,
                "upper": None,
                "method": "cold_start_blend",
                "confidence": "low",
            }
            for d in dates
        ]
    if not out:
        assumptions.append("No sales and no owner estimates yet: add expected daily sales in Settings > Planning.")
    return out, assumptions


def _dec(v: float | None) -> Decimal | None:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    return Decimal(str(round(float(v), 6)))


def run_forecast(
    db: Session,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    *,
    horizon: int = 30,
    triggered_by: str = "user",
    today: dt.date | None = None,
    ml_algorithms: list[str] | None = None,
    run_id: uuid.UUID | None = None,
) -> ForecastRun:
    org = db.get(Organisation, org_id)
    store = db.get(Store, store_id)
    assert org and store and store.org_id == org_id
    run = db.get(ForecastRun, run_id) if run_id else None
    if run is None:
        run = queue_run(db, org, store, horizon=horizon, triggered_by=triggered_by, today=today)
    run.status, run.started_at = "running", utcnow()
    origin, horizon = run.origin_date, run.horizon_days
    db.flush()
    try:
        _execute(db, org, store, run, origin, horizon, ml_algorithms)
        run.status = "completed"
    except Exception as e:
        log.exception("forecast run failed")
        run.status, run.error = "failed", f"{type(e).__name__}: {e}"[:2000]
    run.finished_at = utcnow()
    db.flush()
    return run


def queue_run(
    db: Session,
    org: Organisation,
    store: Store,
    *,
    horizon: int = 30,
    triggered_by: str = "user",
    today: dt.date | None = None,
) -> ForecastRun:
    today = today or dt.datetime.now(ZoneInfo(org.timezone)).date()
    run = ForecastRun(
        org_id=org.id,
        store_id=store.id,
        origin_date=today - dt.timedelta(days=1),  # last complete day
        horizon_days=horizon,
        triggered_by=triggered_by,
        status="queued",
    )
    db.add(run)
    db.flush()
    return run


def _execute(
    db: Session,
    org: Organisation,
    store: Store,
    run: ForecastRun,
    origin: dt.date,
    horizon: int,
    ml_algorithms: list[str] | None,
) -> None:
    tz = org.timezone
    start = origin - dt.timedelta(days=HISTORY_DAYS - 1)
    panel, demo_share = load_product_panel(db, store, start, origin, tz)
    rev = load_revenue_panel(db, store, start, origin, tz)
    events = load_events(db, org.id, store.id)
    run.data_source = "synthetic" if demo_share >= 0.999 else "mixed" if demo_share > 0 else "real"
    days = int((pd.Timestamp(origin) - rev["date"].min()).days) + 1 if not rev.empty else 0
    run.history_days = days
    warnings: list[str] = []
    if run.data_source != "real":
        warnings.append("Includes synthetic demo data: accuracy figures say nothing about real-world performance.")
    rows: list[dict] = []
    if days < fc.MIN_DAYS_BASELINE:
        run.data_sufficiency = "cold_start"
        rows, assumptions = _cold_start(org, panel, rev, origin, horizon, days)
        run.summary = {"assumptions": assumptions}
    else:
        # only forecast items sold in the last 56 days
        recent = panel[panel["date"] > pd.Timestamp(origin) - pd.Timedelta(days=56)]
        active = set(recent.loc[recent["y"] > 0, "series"])
        panel = panel[panel["series"].isin(active)]
        pres = fc.forecast(panel, events, horizon, ml_algorithms) if not panel.empty else None
        rres = fc.forecast(rev, events, horizon, ml_algorithms)
        run.data_sufficiency = rres.sufficiency
        warnings += rres.warnings
        for res, target in ((pres, "product_qty"), (rres, None)):
            if res is None or res.predictions.empty:
                continue
            for r in res.predictions.itertuples(index=False):
                rows.append(
                    {
                        "target": target or r.series,
                        "product_id": r.series if target else None,
                        "date": pd.Timestamp(r.date).date(),
                        "yhat": r.yhat,
                        "lower": r.lower,
                        "upper": r.upper,
                        "method": r.method,
                        "confidence": r.confidence,
                    }
                )
            scope = target or "revenue"
            _persist_models(db, run, scope, res)
        run.selected_models = {"product_qty": pres.selected if pres else {}, "revenue": rres.selected}
        effects = fc.event_effects(rev[rev["series"] == "net_sales"].set_index("date")["y"], events)
        decisions = (pres.feature_decisions if pres else {}) or rres.feature_decisions
        for name, d in decisions.items():
            et = name.split(":", 1)[1]
            db.add(
                DemandFeature(
                    org_id=org.id,
                    run_id=run.id,
                    feature=name,
                    decision=d.get("decision", "insufficient_data"),
                    evidence={"ablation": d, "association": next((e for e in effects if e["event_type"] == et), None)},
                )
            )
        run.summary = {
            "products_forecast": len(active),
            "event_effects": effects,
            "stockout_days_excluded": int(panel["stockout"].sum()) if "stockout" in panel else 0,
            "skipped_algorithms": {**(pres.skipped if pres else {}), **rres.skipped},
        }
    for r in rows:
        db.add(
            ForecastPrediction(
                org_id=org.id,
                run_id=run.id,
                store_id=store.id,
                target=r["target"],
                product_id=uuid.UUID(r["product_id"]) if r["product_id"] else None,
                forecast_date=r["date"],
                predicted=_dec(r["yhat"]) or Decimal(0),
                lower=_dec(r["lower"]),
                upper=_dec(r["upper"]),
                method=r["method"],
                confidence=r["confidence"],
            )
        )
    run.warnings = warnings


def _persist_models(db: Session, run: ForecastRun, scope_prefix: str, res: fc.ForecastResult) -> None:
    settings = get_settings()
    for bucket, algos in res.evaluations.items():
        scope = f"{scope_prefix}/{bucket}"
        sel = res.selected.get(bucket)
        for algo, m in algos.items():
            db.add(
                ModelEvaluation(
                    org_id=run.org_id,
                    run_id=run.id,
                    scope=scope,
                    algorithm=algo.split("+")[0],
                    feature_set="with_events" if algo.endswith("+events") else "default",
                    folds=m["folds"],
                    n_obs=m["n"],
                    wape=_dec(m["wape"]),
                    mae=_dec(m["mae"]),
                    rmse=_dec(m["rmse"]),
                    bias=_dec(m["bias"]),
                    details={"per_fold": m["per_fold"]},
                    selected=(algo == sel),
                    data_source=run.data_source,
                )
            )
        if not sel:
            continue
        prev = (
            db.scalar(
                select(func.max(ModelRecord.version)).where(ModelRecord.org_id == run.org_id, ModelRecord.scope == scope)
            )
            or 0
        )
        db.execute(
            update(ModelRecord)
            .where(ModelRecord.org_id == run.org_id, ModelRecord.scope == scope, ModelRecord.status == "active")
            .values(status="retired")
        )
        model = res.models.get(bucket)
        artifact = None
        if model is not None and model.algorithm == sel.split("+")[0]:
            try:
                import joblib

                path = Path(settings.model_artifact_path) / str(run.org_id) / f"{scope.replace('/', '_')}_v{prev + 1}.joblib"
                path.parent.mkdir(parents=True, exist_ok=True)
                joblib.dump(model, path)
                artifact = str(path)
            except Exception as e:
                run.warnings = [*run.warnings, f"Model artifact not saved: {e}"]
        m = res.evaluations[bucket][sel]
        rec = ModelRecord(
            org_id=run.org_id,
            run_id=run.id,
            scope=scope,
            algorithm=sel,
            version=prev + 1,
            feature_set=model.columns if model is not None else [],
            params={"horizon_bucket": bucket},
            train_end=run.origin_date,
            n_rows=m["n"],
            data_source=run.data_source,
            artifact_path=artifact,
            metrics={k: m[k] for k in ("wape", "mae", "rmse", "bias", "n", "folds")},
            train_start=run.origin_date - dt.timedelta(days=run.history_days - 1),
        )
        db.add(rec)
        _log_mlflow(settings, run, scope, sel, m, res.importances.get(bucket, {}))


def _log_mlflow(settings, run: ForecastRun, scope: str, algo: str, m: dict, importances: dict) -> None:
    if not settings.mlflow_tracking_uri:
        return
    try:
        import mlflow

        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        mlflow.set_experiment(f"dukaaniq-{run.org_id}")
        with mlflow.start_run(run_name=f"{scope}-{algo}"):
            mlflow.log_params(
                {"algorithm": algo, "scope": scope, "data_source": run.data_source, "history_days": run.history_days}
            )
            mlflow.log_metrics({k: float(v) for k, v in m.items() if k in ("wape", "mae", "rmse", "bias") and v is not None})
            if importances:
                mlflow.log_dict(importances, "feature_importance.json")
    except Exception as e:
        run.warnings = [*run.warnings, f"MLflow logging failed: {type(e).__name__}"]


# ---------------------------------------------------------------------------------------------- read side
def latest_run(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> ForecastRun | None:
    return db.scalar(
        select(ForecastRun)
        .where(ForecastRun.org_id == org_id, ForecastRun.store_id == store_id, ForecastRun.status == "completed")
        .order_by(ForecastRun.started_at.desc())
        .limit(1)
    )


def predictions(
    db: Session, run: ForecastRun, target: str, product_id: uuid.UUID | None = None, days: int | None = None
) -> list[ForecastPrediction]:
    q = select(ForecastPrediction).where(ForecastPrediction.run_id == run.id, ForecastPrediction.target == target)
    if product_id:
        q = q.where(ForecastPrediction.product_id == product_id)
    if days:
        q = q.where(ForecastPrediction.forecast_date <= run.origin_date + dt.timedelta(days=days))
    return list(db.scalars(q.order_by(ForecastPrediction.forecast_date)))


def product_demand(db: Session, run: ForecastRun, days: int) -> dict[uuid.UUID, dict]:
    """Sum of predicted units per product over the next `days` days, with interval sums and method."""
    out: dict[uuid.UUID, dict] = {}
    for p in predictions(db, run, "product_qty", days=days):
        if p.product_id is None:
            continue
        o = out.setdefault(
            p.product_id,
            {
                "qty": Decimal(0),
                "lower": Decimal(0),
                "upper": Decimal(0),
                "daily": [],
                "method": p.method,
                "confidence": p.confidence,
                "has_interval": True,
            },
        )
        o["qty"] += Decimal(p.predicted)
        o["daily"].append(float(p.predicted))
        if p.lower is None or p.upper is None:
            o["has_interval"] = False
        else:
            o["lower"] += Decimal(p.lower)
            o["upper"] += Decimal(p.upper)
    return out


def ingredient_requirements(db: Session, run: ForecastRun, days: int) -> list[dict]:
    """Explode forecast menu-item demand through active recipes into ingredient quantities (stock units)."""
    demand = product_demand(db, run, days)
    need: dict[uuid.UUID, dict] = {}
    for pid, d in demand.items():
        prod = db.get(Product, pid)
        if prod is None or prod.product_type != "menu_item":
            continue
        recipe = recipes.active_recipe(db, pid)
        if recipe is None:
            continue
        for req in recipes.requirements(db, recipe, q4(d["qty"])):
            n = need.setdefault(
                req.ingredient.id,
                {
                    "ingredient_id": str(req.ingredient.id),
                    "name": req.ingredient.name,
                    "unit_code": req.ingredient.unit_code,
                    "qty": Decimal(0),
                    "from_items": [],
                },
            )
            n["qty"] += req.qty
            n["from_items"].append(prod.name)
    return [{**v, "qty": str(q4(v["qty"]))} for v in sorted(need.values(), key=lambda v: v["name"])]
