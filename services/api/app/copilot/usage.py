"""AI usage ledger: tokens, estimated cost (from configured per-MTok prices), latency, outcome. Shared by the copilot
and document extraction. Feeds the per-organisation monthly token budget and the LLM metrics."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.copilot.models import AIUsageRecord
from app.copilot.providers.base import Usage
from app.core.config import Settings, get_settings
from app.core.errors import RateLimited
from app.core.observability import LLM_LATENCY, LLM_REQUESTS, LLM_TOKENS

MTOK = Decimal(1_000_000)


def cost_usd(u: Usage, s: Settings | None = None) -> Decimal:
    s = s or get_settings()
    total = (
        Decimal(u.input_tokens) * Decimal(str(s.llm_cost_input_per_mtok_usd))
        + Decimal(u.output_tokens) * Decimal(str(s.llm_cost_output_per_mtok_usd))
        + Decimal(u.cache_read_tokens) * Decimal(str(s.llm_cost_cache_read_per_mtok_usd))
        + Decimal(u.cache_write_tokens) * Decimal(str(s.llm_cost_cache_write_per_mtok_usd))
    )
    return (total / MTOK).quantize(Decimal("0.000001"))


def record(
    db: Session,
    org_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    feature: str,
    provider: str,
    model: str,
    usage: Usage,
    outcome: str,
    latency_ms: int,
    ref_id: uuid.UUID | None = None,
    is_ai: bool = True,
) -> AIUsageRecord | None:
    LLM_REQUESTS.labels(provider, outcome).inc()
    LLM_LATENCY.labels(provider).observe(latency_ms / 1000)
    if not is_ai:  # the rule-based assistant costs nothing and uses no tokens
        return None
    for kind, n in (
        ("input", usage.input_tokens),
        ("output", usage.output_tokens),
        ("cache_read", usage.cache_read_tokens),
        ("cache_write", usage.cache_write_tokens),
    ):
        if n:
            LLM_TOKENS.labels(provider, kind).inc(n)
    row = AIUsageRecord(
        org_id=org_id,
        user_id=user_id,
        feature=feature,
        provider=provider,
        model=model or "",
        outcome=outcome,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_write_tokens=usage.cache_write_tokens,
        cost_usd=cost_usd(usage),
        latency_ms=latency_ms,
        ref_id=ref_id,
    )
    db.add(row)
    return row


def month_start_utc(tz: str, now: dt.datetime | None = None) -> dt.datetime:
    local = (now or dt.datetime.now(dt.UTC)).astimezone(ZoneInfo(tz))
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(dt.UTC)


def month_tokens(db: Session, org_id: uuid.UUID, tz: str) -> int:
    """Budgeted tokens this calendar month (org timezone): input + output + cache writes. Cache reads are billed at a
    small fraction of input and are excluded from the budget (they are still recorded and costed)."""
    total = db.scalar(
        select(
            func.coalesce(
                func.sum(AIUsageRecord.input_tokens + AIUsageRecord.output_tokens + AIUsageRecord.cache_write_tokens), 0
            )
        ).where(AIUsageRecord.org_id == org_id, AIUsageRecord.created_at >= month_start_utc(tz))
    )
    return int(total or 0)


def check_budget(
    db: Session, org_id: uuid.UUID, tz: str, budget: int | None = None, *, feature: str = "ai_assistant"
) -> None:
    from app.commercial import entitlements

    entitlements.require_feature(db, org_id, feature)
    budget = entitlements.ai_token_budget(db, org_id) if budget is None else budget
    used = month_tokens(db, org_id, tz)
    if budget and used >= budget:
        raise RateLimited(
            "This business has used its AI allowance for the month. Reports and analytics still work; AI answers "
            "resume next month or after the plan limit is raised.",
            code="ai_budget_exceeded",
            details={"used_tokens": used, "budget_tokens": budget},
        )


def summary(db: Session, org_id: uuid.UUID, tz: str) -> dict:
    start = month_start_utc(tz)
    rows = db.execute(
        select(
            AIUsageRecord.feature,
            AIUsageRecord.model,
            func.count(),
            func.sum(AIUsageRecord.input_tokens),
            func.sum(AIUsageRecord.output_tokens),
            func.sum(AIUsageRecord.cache_read_tokens),
            func.sum(AIUsageRecord.cache_write_tokens),
            func.sum(AIUsageRecord.cost_usd),
            func.avg(AIUsageRecord.latency_ms),
            func.count().filter(AIUsageRecord.outcome != "ok"),
        )
        .where(AIUsageRecord.org_id == org_id, AIUsageRecord.created_at >= start)
        .group_by(AIUsageRecord.feature, AIUsageRecord.model)
    ).all()
    from app.commercial import entitlements

    budget = entitlements.ai_token_budget(db, org_id)
    used = month_tokens(db, org_id, tz)
    return {
        "month_start": start.isoformat(),
        "budget_tokens": budget,
        "used_tokens": used,
        "remaining_tokens": max(budget - used, 0) if budget else None,
        "cost_is_estimate": True,
        "cost_basis": "configured LLM_COST_* per-million-token prices (USD)",
        "by_feature": [
            {
                "feature": f,
                "model": m,
                "calls": int(n),
                "input_tokens": int(i or 0),
                "output_tokens": int(o or 0),
                "cache_read_tokens": int(cr or 0),
                "cache_write_tokens": int(cw or 0),
                "cost_usd": str((c or Decimal(0)).quantize(Decimal("0.0001"))),
                "avg_latency_ms": int(lat or 0),
                "failed_calls": int(failed or 0),
            }
            for f, m, n, i, o, cr, cw, c, lat, failed in rows
        ],
    }
