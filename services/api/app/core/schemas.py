"""Shared Pydantic base classes and pagination envelope."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, ConfigDict, PlainSerializer

T = TypeVar("T")

# Decimals are serialised as strings so the frontend never loses precision through JS floats.
DecimalStr = Annotated[Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json")]


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class Page(Schema, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class PageParams:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort: Annotated[str | None, Query(description="field or -field")] = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
    ) -> None:
        self.limit, self.offset, self.sort, self.q = limit, offset, sort, q


def apply_sort(query, model, sort: str | None, allowed: set[str], default):  # type: ignore[no-untyped-def]
    if sort:
        desc = sort.startswith("-")
        name = sort.lstrip("-")
        if name in allowed and hasattr(model, name):
            col = getattr(model, name)
            return query.order_by(col.desc() if desc else col.asc())
    return query.order_by(default)


class Message(Schema):
    message: str
