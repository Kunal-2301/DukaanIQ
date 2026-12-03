"""Recipe / BOM management. A sale of a menu item consumes the ingredients of its *active* recipe version.

Per-portion ingredient requirement (in the ingredient's stock unit):
    qty_in_recipe_unit * conversion * (1 + wastage_pct/100) / yield_qty
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import utcnow
from app.core.deps import AuthContext
from app.core.errors import NotFound, ValidationFailed
from app.core.money import ZERO, q2, q4, q6
from app.inventory.models import StockLevel
from app.products.models import Product
from app.products.units import factor
from app.recipes.models import Recipe, RecipeItem


@dataclass
class Requirement:
    ingredient: Product
    qty: Decimal  # stock units per `portions`
    is_packaging: bool


def active_recipe(db: Session, product_id: uuid.UUID) -> Recipe | None:
    return db.scalar(
        select(Recipe).where(Recipe.product_id == product_id, Recipe.is_active.is_(True)).order_by(Recipe.version.desc())
    )


def create_version(
    db: Session, ctx: AuthContext, product_id: uuid.UUID, items: list[dict], yield_qty: Decimal, notes: str | None
) -> Recipe:
    org_id = ctx.require_org()
    product = db.scalar(select(Product).where(Product.id == product_id, Product.org_id == org_id))
    if not product:
        raise NotFound("Menu item not found")
    if product.product_type != "menu_item":
        raise ValidationFailed("Recipes can only be attached to menu items")
    if not items:
        raise ValidationFailed("A recipe needs at least one ingredient")
    if yield_qty <= 0:
        raise ValidationFailed("Yield must be positive")
    recipe_items = []
    for i, it in enumerate(items):
        ing = db.scalar(select(Product).where(Product.id == it["ingredient_id"], Product.org_id == org_id))
        if not ing or not ing.track_inventory:
            raise ValidationFailed("Each ingredient must be an inventory-tracked product")
        if ing.id == product.id:
            raise ValidationFailed("A menu item cannot be its own ingredient")
        factor(db, ing, it["unit_code"])  # validates that the unit converts to the ingredient's stock unit
        if Decimal(it["qty"]) <= 0:
            raise ValidationFailed("Ingredient quantity must be positive")
        recipe_items.append(
            RecipeItem(
                org_id=org_id,
                ingredient_id=ing.id,
                qty=q4(it["qty"]),
                unit_code=it["unit_code"],
                wastage_pct=q4(it.get("wastage_pct", 0)),
                is_packaging=bool(it.get("is_packaging")),
                substitutes=[str(x) for x in it.get("substitutes", [])],
                sort_order=i,
                note=it.get("note"),
            )
        )
    last = db.scalar(select(func.max(Recipe.version)).where(Recipe.product_id == product.id)) or 0
    for r in db.scalars(select(Recipe).where(Recipe.product_id == product.id, Recipe.is_active.is_(True))):
        r.is_active = False
    recipe = Recipe(
        org_id=org_id,
        product_id=product.id,
        version=last + 1,
        is_active=True,
        yield_qty=q4(yield_qty),
        notes=notes,
        effective_from=utcnow(),
        created_by=ctx.user_id,
    )
    recipe.items = recipe_items
    db.add(recipe)
    db.flush()
    audit.record(
        db,
        "recipe.version_created",
        ctx=ctx,
        entity_type="recipe",
        entity_id=recipe.id,
        data={"product_id": str(product.id), "version": recipe.version},
    )
    return recipe


def requirements(db: Session, recipe: Recipe, portions: Decimal) -> list[Requirement]:
    out = []
    for it in recipe.items:
        ing = db.get(Product, it.ingredient_id)
        assert ing is not None
        per_unit = Decimal(it.qty) * factor(db, ing, it.unit_code) * (1 + Decimal(it.wastage_pct) / 100)
        out.append(Requirement(ing, q4(per_unit * portions / Decimal(recipe.yield_qty)), it.is_packaging))
    return out


@dataclass
class CostLine:
    ingredient_id: uuid.UUID
    name: str
    qty: Decimal
    unit_code: str
    unit_cost: Decimal
    cost: Decimal
    cost_source: str  # wac | standard_cost | missing


def cost_breakdown(db: Session, recipe: Recipe, store_id: uuid.UUID | None) -> tuple[list[CostLine], Decimal]:
    """Expected preparation cost per portion, using store WAC (falls back to standard cost, flagged)."""
    lines, total = [], ZERO
    for req in requirements(db, recipe, Decimal("1")):
        lvl = None
        if store_id:
            lvl = db.scalar(
                select(StockLevel).where(StockLevel.store_id == store_id, StockLevel.product_id == req.ingredient.id)
            )
        if lvl and lvl.avg_cost:
            uc, src = Decimal(lvl.avg_cost), "wac"
        elif req.ingredient.standard_cost:
            uc, src = Decimal(req.ingredient.standard_cost), "standard_cost"
        else:
            uc, src = ZERO, "missing"
        c = q6(req.qty * uc)
        total += c
        lines.append(CostLine(req.ingredient.id, req.ingredient.name, req.qty, req.ingredient.unit_code, uc, c, src))
    return lines, q2(total)


def menu_item_costing(db: Session, org_id: uuid.UUID, product: Product, store_id: uuid.UUID | None) -> dict:
    recipe = active_recipe(db, product.id)
    if not recipe:
        return {"product_id": str(product.id), "has_recipe": False}
    lines, cost = cost_breakdown(db, recipe, store_id)
    price = Decimal(product.selling_price)
    # Contribution is computed on the pre-tax price when the price includes GST; tax is not revenue.
    from app.tax.service import get_config, resolve_rate

    cfg = get_config(db, org_id)
    net_price = price
    if cfg.gst_status == "regular" and product.price_includes_tax:
        rate = resolve_rate(db, org_id, product.tax_rate_code, utcnow().date())
        if rate:
            net_price = q2(price * 100 / (100 + Decimal(rate.rate_pct) + Decimal(rate.cess_pct)))
    contribution = net_price - cost
    return {
        "product_id": str(product.id),
        "has_recipe": True,
        "recipe_id": str(recipe.id),
        "version": recipe.version,
        "selling_price": str(price),
        "net_price_excl_tax": str(net_price),
        "cost_per_portion": str(cost),
        "contribution_per_portion": str(q2(contribution)),
        "food_cost_pct": str(q2(cost / net_price * 100)) if net_price else None,
        "missing_costs": [ln.name for ln in lines if ln.cost_source == "missing"],
        "lines": [
            ln.__dict__
            | {
                "ingredient_id": str(ln.ingredient_id),
                "qty": str(ln.qty),
                "unit_cost": str(ln.unit_cost),
                "cost": str(ln.cost),
            }
            for ln in lines
        ],
        "basis": "Cost uses moving weighted-average purchase cost at this store; standard cost where no purchases "
        "exist yet. Excludes labour, rent and other overheads.",
    }
