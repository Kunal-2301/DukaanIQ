"""Copilot persistence: conversations, messages, an append-only audit of every tool call, and an append-only usage
ledger (tokens + estimated cost) shared by the copilot and document extraction."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TenantMixin, TimestampMixin, utcnow


class AIConversation(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ai_conversations"
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived


class AIMessage(IdMixin, TenantMixin, Base):
    __tablename__ = "ai_messages"
    __table_args__ = (Index("ix_ai_messages_conversation", "conversation_id", "created_at"),)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_conversations.id"))
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(80))
    is_ai: Mapped[bool | None] = mapped_column(Boolean)
    stop_reason: Mapped[str | None] = mapped_column(String(30))
    tools_used: Mapped[list[Any]] = mapped_column(default=list)
    citations: Mapped[list[Any]] = mapped_column(default=list)  # [{tool, source, tool_call_id}]
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class AIToolCall(IdMixin, TenantMixin, Base):
    """Append-only audit: who asked, which tool, with what input, whether it was allowed, what came back."""

    __tablename__ = "ai_tool_calls"
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_conversations.id"), index=True)
    store_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stores.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(30))
    tool_name: Mapped[str] = mapped_column(String(60))
    permission: Mapped[str | None] = mapped_column(String(60))
    read_only: Mapped[bool] = mapped_column(Boolean, default=True)
    input: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20))  # ok | denied | invalid | error | unknown
    output: Mapped[dict[str, Any]] = mapped_column(default=dict)  # truncated copy, for traceability of answers
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())


class AIUsageRecord(IdMixin, TenantMixin, Base):
    """Append-only: one row per provider call (copilot turn step or document extraction)."""

    __tablename__ = "ai_usage_records"
    __table_args__ = (Index("ix_ai_usage_org_created", "org_id", "created_at"),)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    feature: Mapped[str] = mapped_column(String(20))  # copilot | document
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(20))  # ok | error | refusal | max_tokens
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ref_id: Mapped[uuid.UUID | None]  # conversation or document id
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, server_default=func.now())
