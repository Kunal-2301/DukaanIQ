import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import select

from app.core.deps import DB, AuthContext, require_perm
from app.core.schemas import Page, PageParams
from app.products import schemas as s
from app.products import service
from app.products.models import Unit
from app.recipes.service import menu_item_costing

router = APIRouter(tags=["products"])
View = Annotated[AuthContext, Depends(require_perm("products.view"))]
Manage = Annotated[AuthContext, Depends(require_perm("products.manage"))]


def _store(x_store_id: Annotated[str | None, Header()] = None) -> uuid.UUID | None:
    try:
        return uuid.UUID(x_store_id) if x_store_id else None
    except ValueError:
        return None


@router.get("/units", response_model=list[s.UnitOut])
def list_units(ctx: View, db: DB) -> list[s.UnitOut]:
    return [s.UnitOut.model_validate(u) for u in db.scalars(select(Unit).order_by(Unit.dimension, Unit.code))]


@router.get("/categories", response_model=list[s.CategoryOut])
def categories(ctx: View, db: DB) -> list[s.CategoryOut]:
    return [s.CategoryOut.model_validate(c) for c in service.list_categories(db, ctx.require_org())]


@router.post("/categories", response_model=s.CategoryOut, status_code=201)
def create_category(data: s.CategoryIn, ctx: Manage, db: DB) -> s.CategoryOut:
    c = service.create_category(db, ctx.require_org(), data)
    db.commit()
    return s.CategoryOut.model_validate(c)


@router.put("/categories/{cid}", response_model=s.CategoryOut)
def update_category(cid: uuid.UUID, data: s.CategoryIn, ctx: Manage, db: DB) -> s.CategoryOut:
    c = service.update_category(db, ctx.require_org(), cid, data)
    db.commit()
    return s.CategoryOut.model_validate(c)


@router.get("/products", response_model=Page[s.ProductOut])
def list_products(
    ctx: View, db: DB, page: Annotated[PageParams, Depends()], store_id: Annotated[uuid.UUID | None, Depends(_store)],
    category_id: uuid.UUID | None = None, product_type: str | None = None,
    status: Annotated[str | None, Query()] = "active", parent_id: uuid.UUID | None = None,
    sellable_only: bool = False,
) -> Page[s.ProductOut]:
    items, total = service.list_products(db, ctx.require_org(), page, category_id=category_id,
                                         product_type=product_type, status=status or None, parent_id=parent_id,
                                         sellable_only=sellable_only)
    allowed = store_id if store_id and ctx.store_allowed(store_id) else None
    return Page(items=service.attach_stock(db, items, allowed), total=total, limit=page.limit, offset=page.offset)


@router.get("/products/lookup", response_model=s.ProductOut)
def lookup(code: Annotated[str, Query(min_length=1, max_length=64)], ctx: View, db: DB,
           store_id: Annotated[uuid.UUID | None, Depends(_store)]) -> s.ProductOut:
    p, _unit = service.lookup(db, ctx.require_org(), code)
    return service.attach_stock(db, [p], store_id if store_id and ctx.store_allowed(store_id) else None)[0]


@router.post("/products", response_model=s.ProductOut, status_code=201)
def create_product(data: s.ProductIn, ctx: Manage, db: DB) -> s.ProductOut:
    p = service.create_product(db, ctx, data, is_demo=bool(ctx.org and ctx.org.is_demo))
    db.commit()
    db.refresh(p)
    return s.ProductOut.model_validate(p)


@router.get("/products/{pid}", response_model=s.ProductOut)
def get_product(pid: uuid.UUID, ctx: View, db: DB, store_id: Annotated[uuid.UUID | None, Depends(_store)]
                ) -> s.ProductOut:
    p = service.get_product(db, ctx.require_org(), pid)
    return service.attach_stock(db, [p], store_id if store_id and ctx.store_allowed(store_id) else None)[0]


@router.patch("/products/{pid}", response_model=s.ProductOut)
def update_product(pid: uuid.UUID, data: s.ProductUpdateIn, ctx: Manage, db: DB) -> s.ProductOut:
    p = service.update_product(db, ctx, pid, data)
    db.commit()
    db.refresh(p)
    return s.ProductOut.model_validate(p)


@router.post("/products/{pid}/barcodes", response_model=s.ProductOut)
def add_barcode(pid: uuid.UUID, data: s.BarcodeIn, ctx: Manage, db: DB) -> s.ProductOut:
    p = service.add_barcode(db, ctx, pid, data)
    db.commit()
    db.refresh(p)
    return s.ProductOut.model_validate(p)


@router.post("/products/{pid}/variants", response_model=list[s.ProductOut], status_code=201)
def generate_variants(pid: uuid.UUID, data: s.VariantGenerateIn, ctx: Manage, db: DB) -> list[s.ProductOut]:
    items = service.generate_variants(db, ctx, pid, data)
    db.commit()
    return [s.ProductOut.model_validate(p) for p in items]


@router.get("/products/{pid}/price-history", response_model=list[s.PriceHistoryOut])
def price_history(pid: uuid.UUID, ctx: View, db: DB) -> list[s.PriceHistoryOut]:
    return [s.PriceHistoryOut.model_validate(r) for r in service.price_history(db, ctx.require_org(), pid)]


@router.get("/products/{pid}/costing")
def costing(pid: uuid.UUID, ctx: View, db: DB, store_id: Annotated[uuid.UUID | None, Depends(_store)]) -> dict:
    p = service.get_product(db, ctx.require_org(), pid)
    return menu_item_costing(db, ctx.require_org(), p, store_id)
