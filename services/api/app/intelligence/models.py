"""Intelligence persistence: forecast runs/predictions, model registry + evaluations, demand feature decisions,
basket associations, recommendations with lifecycle + feedback."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin, utcnow

Num = Numeric(18, 6)


class ForecastRun(IdMixin, TenantMixin, Base):
    __tablename__ = "forecasts"
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | completed | failed
    started_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[dt.datetime | None]
    origin_date: Mapped[dt.date]  # last day of data used (forecasts start the day after)
    horizon_days: Mapped[int] = mapped_column(Integer, default=30)
    history_days: Mapped[int] = mapped_column(Integer, default=0)
    data_sufficiency: Mapped[str] = mapped_column(String(20), default="cold_start")  # cold_start | limited | sufficient
    data_source: Mapped[str] = mapped_column(String(20), default="real")  # real | synthetic | mixed
    selected_models: Mapped[dict[str, Any]] = mapped_column(default=dict)  # bucket -> algorithm
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    warnings: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str] = mapped_column(String(20), default="user")  # user | schedule


class ForecastPrediction(IdMixin, TenantMixin, Base):
    __tablename__ = "forecast_predictions"
    __table_args__ = (Index("ix_forecast_predictions_run_target", "run_id", "target", "product_id", "forecast_date"),)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"))
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    target: Mapped[str] = mapped_column(String(20))  # product_qty | net_sales | bills
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("products.id"))
    forecast_date: Mapped[dt.date]
    predicted: Mapped[Decimal] = mapped_column(Num)
    lower: Mapped[Decimal | None] = mapped_column(Num)
    upper: Mapped[Decimal | None] = mapped_column(Num)
    method: Mapped[str] = mapped_column(String(40))
    confidence: Mapped[str] = mapped_column(String(10))  # low | medium | high


class ModelRecord(IdMixin, TenantMixin, Base):
    __tablename__ = "model_registry_records"
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("forecasts.id", ondelete="SET NULL"))
    scope: Mapped[str] = mapped_column(String(40))  # e.g. product_qty/h7
    algorithm: Mapped[str] = mapped_column(String(40))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | retired
    feature_set: Mapped[list[Any]] = mapped_column(default=list)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    train_start: Mapped[dt.date | None]
    train_end: Mapped[dt.date | None]
    n_rows: Mapped[int] = mapped_column(Integer, default=0)
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    data_source: Mapped[str] = mapped_column(String(20), default="real")
    artifact_path: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class ModelEvaluation(IdMixin, TenantMixin, Base):
    __tablename__ = "model_evaluations"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(40))
    algorithm: Mapped[str] = mapped_column(String(40))
    feature_set: Mapped[str] = mapped_column(String(40), default="default")
    folds: Mapped[int] = mapped_column(Integer)
    n_obs: Mapped[int] = mapped_column(Integer)
    wape: Mapped[Decimal | None] = mapped_column(Num)
    mae: Mapped[Decimal | None] = mapped_column(Num)
    rmse: Mapped[Decimal | None] = mapped_column(Num)
    bias: Mapped[Decimal | None] = mapped_column(Num)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    data_source: Mapped[str] = mapped_column(String(20), default="real")
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class DemandFeature(IdMixin, TenantMixin, Base):
    """Outcome of testing a candidate feature (e.g. wedding season) for this business: measured, not assumed."""

    __tablename__ = "demand_features"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"), index=True)
    feature: Mapped[str] = mapped_column(String(60))
    decision: Mapped[str] = mapped_column(String(20))  # kept | dropped | insufficient_data
    evidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class BasketAssociation(IdMixin, TenantMixin, Base):
    __tablename__ = "basket_associations"
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(index=True)
    antecedent: Mapped[list[Any]] = mapped_column(default=list)  # product ids
    consequent: Mapped[list[Any]] = mapped_column(default=list)
    support: Mapped[Decimal] = mapped_column(Num)
    confidence: Mapped[Decimal] = mapped_column(Num)
    lift: Mapped[Decimal] = mapped_column(Num)
    frequency: Mapped[int] = mapped_column(Integer)
    avg_basket_value: Mapped[Decimal | None] = mapped_column(Num)
    combined_margin: Mapped[Decimal | None] = mapped_column(Num)  # contribution per joint purchase, at current cost
    window_start: Mapped[dt.date]
    window_end: Mapped[dt.date]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Recommendation(IdMixin, TenantMixin, TimestampMixin, Base):
    """A suggestion or alert. Nothing is applied without explicit approval by a permitted user."""

    __tablename__ = "recommendations"
    __table_args__ = (Index("ix_recommendations_org_status", "org_id", "status"),)
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    kind: Mapped[str] = mapped_column(String(30))  # reorder | price_change | bundle | clearance | happy_hour | alert ...
    category: Mapped[str] = mapped_column(String(20))  # action | risk | opportunity | data_quality
    source: Mapped[str] = mapped_column(String(30))  # replenishment | pricing | offers | risk | data_quality
    title: Mapped[str] = mapped_column(String(300))
    explanation: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    assumptions: Mapped[list[Any]] = mapped_column(default=list)
    impact: Mapped[dict[str, Any]] = mapped_column(default=dict)  # estimated money impact (labelled estimates)
    proposal: Mapped[dict[str, Any]] = mapped_column(default=dict)  # what would be applied on approval
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | warning | critical
    priority: Mapped[int] = mapped_column(Integer, default=50)  # 0..100
    confidence: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="new")
    fingerprint: Mapped[str] = mapped_column(String(200))
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID | None]
    valid_until: Mapped[dt.datetime | None]
    snoozed_until: Mapped[dt.datetime | None]
    acted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acted_at: Mapped[dt.datetime | None]
    applied_ref: Mapped[dict[str, Any]] = mapped_column(default=dict)
    outcome: Mapped[dict[str, Any]] = mapped_column(default=dict)
    data_source: Mapped[str] = mapped_column(String(20), default="real")


class RecommendationFeedback(IdMixin, TenantMixin, Base):
    __tablename__ = "recommendation_feedback"
    recommendation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recommendations.id"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(20))  # viewed | accepted | rejected | snoozed | applied | comment
    reason: Mapped[str | None] = mapped_column(String(60))
    comment: Mapped[str | None] = mapped_column(Text)
    useful: Mapped[bool | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
