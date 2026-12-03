import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import Field

from app.core.deps import DB, AuthContext, require_perm
from app.core.errors import NotFound
from app.core.schemas import DecimalStr, Schema
from app.recipes import service
from app.recipes.models import Recipe

router = APIRouter(prefix="/recipes", tags=["recipes"])
Manage = Annotated[AuthContext, Depends(require_perm("recipes.manage"))]
View = Annotated[AuthContext, Depends(require_perm("products.view"))]


class RecipeItemIn(Schema):
    ingredient_id: uuid.UUID
    qty: DecimalStr = Field(gt=0)
    unit_code: str
    wastage_pct: DecimalStr = Field(default=Decimal("0"), ge=0, le=100)
    is_packaging: bool = False
    substitutes: list[uuid.UUID] = Field(default_factory=list)
    note: str | None = None


class RecipeIn(Schema):
    product_id: uuid.UUID
    yield_qty: DecimalStr = Field(default=Decimal("1"), gt=0)
    notes: str | None = None
    items: list[RecipeItemIn] = Field(min_length=1)


def _out(r: Recipe) -> dict:
    return {
        "id": str(r.id),
        "product_id": str(r.product_id),
        "version": r.version,
        "is_active": r.is_active,
        "yield_qty": str(r.yield_qty),
        "notes": r.notes,
        "effective_from": r.effective_from.isoformat() if r.effective_from else None,
        "items": [
            {
                "id": str(i.id),
                "ingredient_id": str(i.ingredient_id),
                "qty": str(i.qty),
                "unit_code": i.unit_code,
                "wastage_pct": str(i.wastage_pct),
                "is_packaging": i.is_packaging,
                "substitutes": i.substitutes,
                "note": i.note,
            }
            for i in r.items
        ],
    }


@router.post("", status_code=201)
def create(data: RecipeIn, ctx: Manage, db: DB) -> dict:
    r = service.create_version(db, ctx, data.product_id, [i.model_dump() for i in data.items], data.yield_qty, data.notes)
    db.commit()
    return _out(r)


@router.get("/by-product/{product_id}")
def by_product(product_id: uuid.UUID, ctx: View, db: DB) -> dict:
    from sqlalchemy import select

    versions = db.scalars(
        select(Recipe)
        .where(Recipe.org_id == ctx.require_org(), Recipe.product_id == product_id)
        .order_by(Recipe.version.desc())
    ).all()
    if not versions:
        raise NotFound("No recipe for this item yet")
    return {"active": next((_out(v) for v in versions if v.is_active), None), "versions": [_out(v) for v in versions]}


@router.get("/{recipe_id}/cost")
def cost(recipe_id: uuid.UUID, ctx: View, db: DB, x_store_id: Annotated[str | None, Header()] = None) -> dict:
    r = db.get(Recipe, recipe_id)
    if not r or r.org_id != ctx.org_id:
        raise NotFound("Recipe not found")
    lines, total = service.cost_breakdown(db, r, uuid.UUID(x_store_id) if x_store_id else None)
    return {
        "recipe_id": str(r.id),
        "cost_per_portion": str(total),
        "lines": [
            {
                **ln.__dict__,
                "ingredient_id": str(ln.ingredient_id),
                "qty": str(ln.qty),
                "unit_cost": str(ln.unit_cost),
                "cost": str(ln.cost),
            }
            for ln in lines
        ],
    }
