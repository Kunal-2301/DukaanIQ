import datetime as dt
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select

from app.commercial import entitlements
from app.core.config import get_settings
from app.core.deps import DB, StoreContext, store_perm
from app.core.errors import NotFound
from app.core.money import q2, q4
from app.core.schemas import DecimalStr, Schema
from app.intelligence import basket, data_quality, engine, pipeline, pricing, recommendations, replenishment
from app.intelligence.models import DemandFeature, ForecastRun, ModelEvaluation, ModelRecord
from app.products.models import Category, Product

router = APIRouter(prefix="/intelligence", tags=["intelligence"])
FView = Annotated[StoreContext, Depends(store_perm("forecasting.view"))]
FRun = Annotated[StoreContext, Depends(store_perm("forecasting.run"))]
AView = Annotated[StoreContext, Depends(store_perm("analytics.view"))]
RView = Annotated[StoreContext, Depends(store_perm("recommendations.view"))]
RAct = Annotated[StoreContext, Depends(store_perm("recommendations.act"))]


def _f(v: Decimal | None) -> str | None:
    return str(q2(Decimal(v))) if v is not None else None


def _run(r: ForecastRun) -> dict:
    return {
        "id": str(r.id),
        "status": r.status,
        "origin_date": r.origin_date.isoformat(),
        "horizon_days": r.horizon_days,
        "history_days": r.history_days,
        "data_sufficiency": r.data_sufficiency,
        "data_source": r.data_source,
        "selected_models": r.selected_models,
        "summary": r.summary,
        "warnings": r.warnings,
        "error": r.error,
        "started_at": r.started_at.isoformat(),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "triggered_by": r.triggered_by,
    }


def _get_run(db, sc: StoreContext, run_id: uuid.UUID) -> ForecastRun:
    r = db.scalar(
        select(ForecastRun).where(
            ForecastRun.id == run_id, ForecastRun.org_id == sc.org_id, ForecastRun.store_id == sc.store_id
        )
    )
    if r is None:
        raise NotFound("Forecast run not found")
    return r


# ------------------------------------------------------------------------------------------ data quality
@router.get("/data-quality")
def dq_report(sc: AView, db: DB, days: Annotated[int, Query(ge=7, le=365)] = 90) -> dict:
    return data_quality.run_checks(db, sc.store, tz=sc.org.timezone, days=days, persist=False)


@router.post("/data-quality/run")
def dq_run(sc: AView, db: DB) -> dict:
    out = data_quality.run_checks(db, sc.store, tz=sc.org.timezone)
    db.commit()
    return out


# ------------------------------------------------------------------------------------------ forecasting
class ForecastIn(Schema):
    horizon_days: int = Field(default=30, ge=1, le=90)
    wait: bool = False  # run inline instead of queueing (small shops / edge)


@router.post("/forecasts", status_code=202)
def run_forecast(data: ForecastIn, sc: FRun, db: DB) -> dict:
    entitlements.require_feature(db, sc.org_id, "forecasting")
    run = pipeline.queue_run(db, sc.org, sc.store, horizon=data.horizon_days)
    db.commit()
    settings = get_settings()
    if data.wait or settings.jobs_inline:
        pipeline.run_forecast(db, sc.org_id, sc.store_id, run_id=run.id)
        db.commit()
    else:
        from app.worker import forecast

        forecast.delay(str(sc.org_id), str(sc.store_id), str(run.id))
    db.refresh(run)
    return _run(run)


@router.get("/forecasts")
def list_runs(sc: FView, db: DB, limit: Annotated[int, Query(le=100)] = 20) -> list[dict]:
    rows = db.scalars(
        select(ForecastRun)
        .where(ForecastRun.org_id == sc.org_id, ForecastRun.store_id == sc.store_id)
        .order_by(ForecastRun.started_at.desc())
        .limit(limit)
    )
    return [_run(r) for r in rows]


@router.get("/forecasts/latest")
def latest(sc: FView, db: DB) -> dict:
    run = pipeline.latest_run(db, sc.org_id, sc.store_id)
    if run is None:
        return {"run": None, "message": "No forecast yet. Run one from Forecasts."}
    series = {}
    for target in ("net_sales", "bills"):
        series[target] = [
            {
                "date": p.forecast_date.isoformat(),
                "predicted": _f(p.predicted),
                "lower": _f(p.lower),
                "upper": _f(p.upper),
                "method": p.method,
                "confidence": p.confidence,
            }
            for p in pipeline.predictions(db, run, target)
        ]
    return {
        "run": _run(run),
        "series": series,
        "label": "Forecast (estimate)" + (" on synthetic demo data" if run.data_source != "real" else ""),
    }


@router.get("/forecasts/{run_id}/products")
def product_totals(run_id: uuid.UUID, sc: FView, db: DB, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict:
    run = _get_run(db, sc, run_id)
    demand = pipeline.product_demand(db, run, days)
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(demand) or [None])))}
    items = [
        {
            "product_id": str(pid),
            "name": prods[pid].name if pid in prods else None,
            "unit_code": prods[pid].unit_code if pid in prods else None,
            "qty": str(q2(d["qty"])),
            "lower": str(q2(d["lower"])) if d["has_interval"] else None,
            "upper": str(q2(d["upper"])) if d["has_interval"] else None,
            "method": d["method"],
            "confidence": d["confidence"],
        }
        for pid, d in demand.items()
    ]
    items.sort(key=lambda r: -Decimal(r["qty"]))
    return {
        "run_id": str(run.id),
        "days": days,
        "items": items,
        "note": "Interval sums are approximate (daily intervals added).",
    }


@router.get("/forecasts/{run_id}/products/{product_id}")
def product_daily(run_id: uuid.UUID, product_id: uuid.UUID, sc: FView, db: DB) -> list[dict]:
    run = _get_run(db, sc, run_id)
    return [
        {
            "date": p.forecast_date.isoformat(),
            "predicted": str(q4(p.predicted)),
            "lower": str(q4(p.lower)) if p.lower is not None else None,
            "upper": str(q4(p.upper)) if p.upper is not None else None,
            "method": p.method,
            "confidence": p.confidence,
        }
        for p in pipeline.predictions(db, run, "product_qty", product_id)
    ]


@router.get("/forecasts/{run_id}/categories")
def category_totals(run_id: uuid.UUID, sc: FView, db: DB, days: Annotated[int, Query(ge=1, le=90)] = 7) -> list[dict]:
    run = _get_run(db, sc, run_id)
    demand = pipeline.product_demand(db, run, days)
    rows = db.execute(
        select(Product.id, Product.selling_price, Category.name)
        .outerjoin(Category, Category.id == Product.category_id)
        .where(Product.id.in_(list(demand) or [None]))
    )
    agg: dict[str, Decimal] = defaultdict(Decimal)
    units: dict[str, Decimal] = defaultdict(Decimal)
    for pid, price, cat in rows:
        agg[cat or "Uncategorised"] += demand[pid]["qty"] * Decimal(price)
        units[cat or "Uncategorised"] += demand[pid]["qty"]
    return [
        {"category": k, "units": str(q2(units[k])), "value_at_current_prices": str(q2(v))}
        for k, v in sorted(agg.items(), key=lambda kv: -kv[1])
    ]


@router.get("/forecasts/{run_id}/ingredients")
def ingredients(run_id: uuid.UUID, sc: FView, db: DB, days: Annotated[int, Query(ge=1, le=60)] = 7) -> dict:
    run = _get_run(db, sc, run_id)
    return {
        "days": days,
        "items": pipeline.ingredient_requirements(db, run, days),
        "basis": "Forecast menu-item demand × active recipe quantities (incl. preparation wastage).",
    }


@router.get("/forecasts/{run_id}/hourly")
def hourly(run_id: uuid.UUID, sc: FView, db: DB, day: dt.date) -> dict:
    run = _get_run(db, sc, run_id)
    pred = next((p for p in pipeline.predictions(db, run, "net_sales") if p.forecast_date == day), None)
    if pred is None:
        raise NotFound("No forecast for that date")
    tz = sc.org.timezone
    hist = pipeline.load_hourly(db, sc.store, run.origin_date - dt.timedelta(days=55), run.origin_date, tz)
    from app.intelligence.forecasting import hourly_profile

    prof = hourly_profile(hist) if not hist.empty else None
    rows = []
    if prof is not None:
        for _, r in prof[prof["dow"] == day.weekday()].sort_values("hour").iterrows():
            rows.append(
                {
                    "hour": int(r["hour"]),
                    "share": round(float(r["share"]), 4),
                    "predicted_net_sales": str(q2(Decimal(pred.predicted) * Decimal(str(r["share"])))),
                }
            )
    return {
        "date": day.isoformat(),
        "daily_predicted": _f(pred.predicted),
        "items": rows,
        "method": "Daily forecast × share of sales by hour on the same weekday over the last 8 weeks.",
    }


@router.get("/forecasts/{run_id}/evaluations")
def evaluations(run_id: uuid.UUID, sc: FView, db: DB) -> dict:
    run = _get_run(db, sc, run_id)
    rows = db.scalars(
        select(ModelEvaluation).where(ModelEvaluation.run_id == run.id).order_by(ModelEvaluation.scope, ModelEvaluation.wape)
    )
    return {
        "run_id": str(run.id),
        "data_source": run.data_source,
        "items": [
            {
                "scope": e.scope,
                "algorithm": e.algorithm,
                "feature_set": e.feature_set,
                "folds": e.folds,
                "n_obs": e.n_obs,
                "wape": str(round(e.wape, 4)) if e.wape is not None else None,
                "mae": str(round(e.mae, 4)) if e.mae is not None else None,
                "rmse": str(round(e.rmse, 4)) if e.rmse is not None else None,
                "bias": str(round(e.bias, 4)) if e.bias is not None else None,
                "selected": e.selected,
                "per_fold": e.details.get("per_fold", []),
            }
            for e in rows
        ],
        "metric_notes": "Rolling-origin backtest on this shop's own history (no random splits). WAPE = total "
        "absolute error ÷ total actual. "
        + ("Computed on synthetic demo data: not evidence of real-world accuracy." if run.data_source != "real" else ""),
    }


@router.get("/forecasts/{run_id}/features")
def features(run_id: uuid.UUID, sc: FView, db: DB) -> dict:
    run = _get_run(db, sc, run_id)
    rows = db.scalars(select(DemandFeature).where(DemandFeature.run_id == run.id))
    return {
        "items": [{"feature": f.feature, "decision": f.decision, "evidence": f.evidence} for f in rows],
        "note": "Events are tested, not assumed: a feature is kept only if it improves backtest accuracy. "
        "Associations do not prove that the event causes the change.",
    }


@router.get("/models")
def models(sc: FView, db: DB, scope: str | None = None) -> list[dict]:
    q = select(ModelRecord).where(ModelRecord.org_id == sc.org_id)
    if scope:
        q = q.where(ModelRecord.scope == scope)
    return [
        {
            "id": str(m.id),
            "scope": m.scope,
            "algorithm": m.algorithm,
            "version": m.version,
            "status": m.status,
            "metrics": m.metrics,
            "train_start": m.train_start.isoformat() if m.train_start else None,
            "train_end": m.train_end.isoformat() if m.train_end else None,
            "data_source": m.data_source,
            "feature_set": m.feature_set,
            "created_at": m.created_at.isoformat(),
            "has_artifact": bool(m.artifact_path),
        }
        for m in db.scalars(q.order_by(ModelRecord.created_at.desc()).limit(100))
    ]


# ------------------------------------------------------------------------------------------ basket / replenishment / pricing
@router.get("/basket")
def basket_rules(
    sc: AView,
    db: DB,
    days: Annotated[int, Query(ge=7, le=365)] = 90,
    min_support: Annotated[float, Query(gt=0, le=1)] = 0.01,
    min_count: Annotated[int, Query(ge=2)] = 5,
) -> dict:
    return basket.analyse(db, sc.org_id, sc.store_id, sc.org.timezone, days, min_support, min_count, persist=False)


@router.get("/replenishment")
def replenish(
    sc: Annotated[StoreContext, Depends(store_perm("procurement.view"))],
    db: DB,
    budget: DecimalStr | None = None,
    review_days: Annotated[int, Query(ge=1, le=60)] = 7,
    service_level: Literal["0.9", "0.95", "0.98"] = "0.95",
    include_ok: bool = False,
    use_saved_budget: bool = True,
) -> dict:
    """Reorder plan. Without `budget` the saved purchasing budget (Settings) limits it unless `use_saved_budget=false`."""
    res = replenishment.suggest(
        db,
        sc.org_id,
        sc.store_id,
        review_days=review_days,
        service_level=float(service_level),
        budget=budget,
        use_saved_budget=use_saved_budget,
        only_needed=not include_ok,
    )
    return {**res, "items": [replenishment.serialise(s) for s in res["items"]]}


class WhatIfIn(Schema):
    product_id: uuid.UUID
    new_price: DecimalStr = Field(gt=0)
    baseline_daily_qty: DecimalStr | None = Field(default=None, ge=0)
    horizon_days: int = Field(default=30, ge=1, le=365)


@router.post("/pricing/what-if")
def what_if(data: WhatIfIn, sc: Annotated[StoreContext, Depends(store_perm("reports.financial"))], db: DB) -> dict:
    return pricing.what_if(
        db, sc.org_id, sc.store_id, data.product_id, data.new_price, data.baseline_daily_qty, data.horizon_days
    )


# ------------------------------------------------------------------------------------------ recommendations
@router.post("/recommendations/generate")
def generate(sc: RAct, db: DB) -> dict:
    entitlements.require_feature(db, sc.org_id, "advanced_analytics")
    out = engine.generate_all(db, sc.org_id, sc.store_id)
    db.commit()
    return out


@router.get("/recommendations")
def list_recs(
    sc: RView,
    db: DB,
    status: Annotated[list[str] | None, Query()] = None,
    kind: str | None = None,
    category: str | None = None,
    limit: Annotated[int, Query(le=200)] = 50,
    offset: int = 0,
) -> dict:
    rows, total = recommendations.list_recs(
        db, sc.org_id, status=status, kind=kind, category=category, store_id=sc.store_id, limit=limit, offset=offset
    )
    return {"items": [recommendations.to_dict(r) for r in rows], "total": total}


@router.get("/recommendations/{rid}")
def get_rec(rid: uuid.UUID, sc: RView, db: DB) -> dict:
    r = recommendations.get(db, sc.org_id, rid)
    recommendations.mark_viewed(db, r, sc.auth)
    db.commit()
    return recommendations.to_dict(r)


class ActIn(Schema):
    reason: str | None = Field(default=None, max_length=60)
    comment: str | None = Field(default=None, max_length=1000)
    useful: bool | None = None
    snooze_days: int = Field(default=7, ge=1, le=90)


@router.post("/recommendations/{rid}/{action}")
def act(
    rid: uuid.UUID,
    action: Literal["accept", "reject", "snooze", "resolve", "apply", "feedback"],
    sc: RAct,
    db: DB,
    data: ActIn | None = None,
) -> dict:
    data = data or ActIn()
    r = recommendations.get(db, sc.org_id, rid)
    if action == "apply":
        recommendations.apply(db, r, sc.auth)
    elif action == "feedback":
        recommendations.feedback(db, r, sc.auth, useful=data.useful, comment=data.comment, reason=data.reason)
    else:
        recommendations.act(
            db,
            r,
            sc.auth,
            action,
            reason=data.reason,
            comment=data.comment,
            useful=data.useful,
            snooze_days=data.snooze_days,
        )
    db.commit()
    return recommendations.to_dict(r)


@router.get("/action-centre")
def action_centre(sc: RView, db: DB) -> dict:
    rows, _ = recommendations.list_recs(db, sc.org_id, status=["new", "viewed", "accepted"], store_id=sc.store_id, limit=200)
    sections: dict[str, list] = defaultdict(list)
    names = {
        "reorder": "suggested_purchases",
        "frequent_stockout": "predicted_shortages",
        "happy_hour": "low_demand_periods",
        "bundle": "potential_offers",
        "clearance": "potential_offers",
        "purchase_cost_increase": "supplier_price_increases",
        "price_change": "recommended_actions",
        "unusual_expense": "unusual_expenses",
        "data_quality": "data_quality",
    }
    for r in rows:
        sections[names.get(r.kind, "business_risks")].append(recommendations.to_dict(r))
    alerts = [recommendations.to_dict(r) for r in rows if r.severity in ("critical", "warning")][:5]
    run = pipeline.latest_run(db, sc.org_id, sc.store_id)
    return {
        "important_alerts": alerts,
        "sections": sections,
        "open_count": len(rows),
        "last_forecast": _run(run) if run else None,
        "note": "Every item explains why it was generated. Nothing is applied without your approval.",
    }
