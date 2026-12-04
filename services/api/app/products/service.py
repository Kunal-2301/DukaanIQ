"""Product catalogue: categories, products, variants, barcodes, unit conversions and price history."""

from __future__ import annotations

import itertools
import re
import secrets
import uuid
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.deps import AuthContext
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.schemas import PageParams, apply_sort
from app.inventory.models import StockLevel
from app.organisations.models import Organisation, Store
from app.organisations.service import register_org_init_hook
from app.organisations.verticals import VERTICALS
from app.products import schemas as s
from app.products.models import Category, PriceHistory, Product, ProductBarcode, ProductUnitConversion
from app.products.units import units

PRICE_FIELDS = ("selling_price", "mrp", "wholesale_price", "min_selling_price", "standard_cost")


# ---------------------------------------------------------------- categories
def list_categories(db: Session, org_id: uuid.UUID) -> list[Category]:
    return list(
        db.scalars(
            select(Category)
            .where(Category.org_id == org_id, Category.is_active.is_(True))
            .order_by(Category.sort_order, Category.name)
        )
    )


def create_category(db: Session, org_id: uuid.UUID, data: s.CategoryIn) -> Category:
    if data.parent_id:
        get_category(db, org_id, data.parent_id)
    exists = db.scalar(
        select(Category.id).where(
            Category.org_id == org_id,
            Category.name == data.name,
            Category.parent_id == data.parent_id if data.parent_id else Category.parent_id.is_(None),
        )
    )
    if exists:
        raise Conflict("Category already exists")
    c = Category(org_id=org_id, **data.model_dump())
    db.add(c)
    db.flush()
    return c


def get_category(db: Session, org_id: uuid.UUID, cid: uuid.UUID) -> Category:
    c = db.scalar(select(Category).where(Category.id == cid, Category.org_id == org_id))
    if not c:
        raise NotFound("Category not found")
    return c


def update_category(db: Session, org_id: uuid.UUID, cid: uuid.UUID, data: s.CategoryIn) -> Category:
    c = get_category(db, org_id, cid)
    if data.parent_id == cid:
        raise ValidationFailed("A category cannot be its own parent")
    c.name, c.parent_id, c.sort_order = data.name, data.parent_id, data.sort_order
    return c


@register_org_init_hook
def _seed_categories(db: Session, org: Organisation, store: Store, data) -> None:  # type: ignore[no-untyped-def]
    for i, name in enumerate(VERTICALS[org.business_type]["default_categories"]):
        db.add(Category(org_id=org.id, name=name, sort_order=i))


# ---------------------------------------------------------------- helpers
def _ean13_check(d12: str) -> str:
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(d12))
    return str((10 - total % 10) % 10)


def generate_internal_barcode(db: Session, org_id: uuid.UUID) -> str:
    """EAN-13 in the GS1 '2x' in-store range (not globally registered; for shop-internal labels only)."""
    for _ in range(20):
        d12 = "29" + "".join(str(secrets.randbelow(10)) for _ in range(10))
        code = d12 + _ean13_check(d12)
        if not db.scalar(select(ProductBarcode.id).where(ProductBarcode.org_id == org_id, ProductBarcode.barcode == code)):
            return code
    raise Conflict("Could not generate a unique barcode, try again")


def _slug(text: str, n: int = 8) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())[:n] or "ITEM"


def _unique_sku(db: Session, org_id: uuid.UUID, base: str) -> str:
    sku = base
    for i in itertools.count(1):
        if not db.scalar(select(Product.id).where(Product.org_id == org_id, Product.sku == sku)):
            return sku
        sku = f"{base}-{i}"
    raise AssertionError  # pragma: no cover


def _check_unit(db: Session, code: str) -> None:
    if code not in units(db):
        raise ValidationFailed(f"Unknown unit '{code}'")


def _add_barcode(
    db: Session,
    org_id: uuid.UUID,
    product: Product,
    code: str,
    *,
    unit_code: str | None = None,
    source: str = "manual",
    primary: bool = True,
) -> None:
    if db.scalar(select(ProductBarcode.id).where(ProductBarcode.org_id == org_id, ProductBarcode.barcode == code)):
        raise Conflict(f"Barcode {code} is already assigned to another product", code="barcode_taken")
    product.barcodes.append(
        ProductBarcode(org_id=org_id, barcode=code, unit_code=unit_code, source=source, is_primary=primary)
    )


# ---------------------------------------------------------------- products
def create_product(
    db: Session, ctx: AuthContext, data: s.ProductIn, *, parent: Product | None = None, is_demo: bool = False
) -> Product:
    org_id = ctx.require_org()
    _check_unit(db, data.unit_code)
    if data.category_id:
        get_category(db, org_id, data.category_id)
    sku = data.sku.upper() if data.sku else _unique_sku(db, org_id, _slug(data.name))
    if db.scalar(select(Product.id).where(Product.org_id == org_id, Product.sku == sku)):
        raise Conflict(f"SKU {sku} already exists", code="sku_taken")
    from app.commercial import entitlements

    active = (
        db.scalar(
            select(func.count()).select_from(Product).where(Product.org_id == org_id, Product.status != "discontinued")
        )
        or 0
    )
    entitlements.check_limit(db, org_id, "products", active)
    track = data.track_inventory
    if track is None:
        track = data.product_type in ("standard", "ingredient")
    if data.product_type in ("menu_item", "variant_parent"):
        track = False
    p = Product(
        org_id=org_id,
        sku=sku,
        product_type=data.product_type,
        parent_id=parent.id if parent else None,
        variant_attributes=data.variant_attributes,
        track_inventory=track,
        is_demo=is_demo,
        **data.model_dump(include=set(s.ProductBase.model_fields)),
    )
    db.add(p)
    db.flush()
    for c in data.conversions:
        _check_unit(db, c.unit_code)
        p.conversions.append(ProductUnitConversion(org_id=org_id, unit_code=c.unit_code, factor=c.factor))
    for i, code in enumerate(data.barcodes):
        _add_barcode(db, org_id, p, code, primary=i == 0)
    if data.generate_barcode and not data.barcodes:
        _add_barcode(db, org_id, p, generate_internal_barcode(db, org_id), source="generated")
    for f in PRICE_FIELDS:
        v = getattr(p, f)
        if v is not None:
            db.add(
                PriceHistory(
                    org_id=org_id,
                    product_id=p.id,
                    price_type=f,
                    old_value=None,
                    new_value=v,
                    reason="initial",
                    source="manual",
                    changed_by=ctx.user_id,
                )
            )
    db.flush()
    return p


def get_product(db: Session, org_id: uuid.UUID, pid: uuid.UUID) -> Product:
    p = db.scalar(select(Product).where(Product.id == pid, Product.org_id == org_id))
    if not p:
        raise NotFound("Product not found")
    return p


def update_product(db: Session, ctx: AuthContext, pid: uuid.UUID, data: s.ProductUpdateIn) -> Product:
    org_id = ctx.require_org()
    p = get_product(db, org_id, pid)
    changes = data.model_dump(exclude_unset=True, exclude={"price_change_reason", "conversions"})
    price_changes = {k: v for k, v in changes.items() if k in PRICE_FIELDS and v != getattr(p, k)}
    old_prices = {k: getattr(p, k) for k in price_changes}
    if price_changes and not ctx.has("prices.manage"):
        raise Forbidden("You do not have permission to change prices", details={"missing": ["prices.manage"]})
    if changes.get("category_id"):
        get_category(db, org_id, changes["category_id"])
    for k, v in changes.items():
        setattr(p, k, v)
    if p.min_selling_price is not None and p.selling_price < p.min_selling_price:
        raise ValidationFailed("Selling price is below the minimum selling price")
    if p.mrp is not None and p.selling_price > p.mrp:
        raise ValidationFailed("Selling price cannot exceed MRP")
    for f, new in price_changes.items():
        db.add(
            PriceHistory(
                org_id=org_id,
                product_id=p.id,
                price_type=f,
                old_value=old_prices[f],
                new_value=new,
                reason=data.price_change_reason,
                source="manual",
                changed_by=ctx.user_id,
            )
        )
    if data.conversions is not None:
        p.conversions.clear()
        db.flush()
        for c in data.conversions:
            _check_unit(db, c.unit_code)
            p.conversions.append(ProductUnitConversion(org_id=org_id, unit_code=c.unit_code, factor=c.factor))
    db.flush()
    if price_changes:
        audit.record(
            db,
            "product.price_changed",
            ctx=ctx,
            entity_type="product",
            entity_id=p.id,
            data={k: str(v) for k, v in price_changes.items()},
        )
    return p


def record_price_change(
    db: Session, ctx: AuthContext, p: Product, field: str, new: Decimal, *, reason: str | None, source: str
) -> None:
    old = getattr(p, field)
    if old == new:
        return
    db.add(
        PriceHistory(
            org_id=p.org_id,
            product_id=p.id,
            price_type=field,
            old_value=old,
            new_value=new,
            reason=reason,
            source=source,
            changed_by=ctx.user_id,
        )
    )
    setattr(p, field, new)


def list_products(
    db: Session,
    org_id: uuid.UUID,
    page: PageParams,
    *,
    category_id: uuid.UUID | None = None,
    product_type: str | None = None,
    status: str | None = "active",
    store_id: uuid.UUID | None = None,
    parent_id: uuid.UUID | None = None,
    sellable_only: bool = False,
) -> tuple[list[Product], int]:
    q = select(Product).where(Product.org_id == org_id)
    if page.q:
        like = f"%{page.q.strip()}%"
        bc = select(ProductBarcode.product_id).where(ProductBarcode.org_id == org_id, ProductBarcode.barcode == page.q)
        q = q.where(
            or_(Product.name.ilike(like), Product.sku.ilike(like), Product.local_name.ilike(like), Product.id.in_(bc))
        )
    if category_id:
        q = q.where(Product.category_id == category_id)
    if product_type:
        q = q.where(Product.product_type.in_(product_type.split(",")))
    if status:
        q = q.where(Product.status == status)
    if parent_id:
        q = q.where(Product.parent_id == parent_id)
    if sellable_only:
        q = q.where(Product.product_type.in_(("standard", "menu_item")))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    q = apply_sort(q, Product, page.sort, {"name", "sku", "selling_price", "created_at"}, Product.name)
    items = list(db.scalars(q.limit(page.limit).offset(page.offset)))
    return items, total


def attach_stock(db: Session, products: list[Product], store_id: uuid.UUID | None) -> list[s.ProductOut]:
    levels: dict[uuid.UUID, StockLevel] = {}
    if store_id and products:
        for lvl in db.scalars(
            select(StockLevel).where(StockLevel.store_id == store_id, StockLevel.product_id.in_([p.id for p in products]))
        ):
            levels[lvl.product_id] = lvl
    out = []
    for p in products:
        o = s.ProductOut.model_validate(p)
        if p.track_inventory and store_id:
            lvl = levels.get(p.id)
            o.stock_qty = lvl.qty_on_hand if lvl else Decimal("0")
            o.avg_cost = lvl.avg_cost if lvl else None
        out.append(o)
    return out


def lookup(db: Session, org_id: uuid.UUID, code: str) -> tuple[Product, str | None]:
    """Exact match on barcode (returns the barcode's unit, e.g. a carton) or SKU — used by scanners."""
    code = code.strip()
    bc = db.scalar(select(ProductBarcode).where(ProductBarcode.org_id == org_id, ProductBarcode.barcode == code))
    if bc:
        return get_product(db, org_id, bc.product_id), bc.unit_code
    p = db.scalar(select(Product).where(Product.org_id == org_id, Product.sku == code.upper()))
    if not p:
        raise NotFound("No product with this barcode or SKU", code="barcode_not_found")
    return p, None


def add_barcode(db: Session, ctx: AuthContext, pid: uuid.UUID, data: s.BarcodeIn) -> Product:
    org_id = ctx.require_org()
    p = get_product(db, org_id, pid)
    if data.unit_code:
        _check_unit(db, data.unit_code)
    if data.generate or not data.barcode:
        _add_barcode(
            db,
            org_id,
            p,
            generate_internal_barcode(db, org_id),
            unit_code=data.unit_code,
            source="generated",
            primary=not p.barcodes,
        )
    else:
        _add_barcode(db, org_id, p, data.barcode, unit_code=data.unit_code, primary=not p.barcodes)
    db.flush()
    return p


def generate_variants(db: Session, ctx: AuthContext, pid: uuid.UUID, data: s.VariantGenerateIn) -> list[Product]:
    """Creates one child product per attribute combination (e.g. size x colour), each with its own SKU/barcode."""
    org_id = ctx.require_org()
    parent = get_product(db, org_id, pid)
    if parent.product_type == "standard":
        has_stock = db.scalar(
            select(func.count())
            .select_from(StockLevel)
            .where(StockLevel.product_id == parent.id, StockLevel.qty_on_hand != 0)
        )
        if has_stock:
            raise ValidationFailed("This product already has stock; create variants on a new parent product")
        parent.product_type = "variant_parent"
        parent.track_inventory = False
    elif parent.product_type != "variant_parent":
        raise ValidationFailed("Variants can only be generated for retail products")
    keys = list(data.attributes)
    existing = {
        tuple(sorted(c.variant_attributes.items()))
        for c in db.scalars(select(Product).where(Product.parent_id == parent.id))
    }
    created = []
    for combo in itertools.product(*(data.attributes[k] for k in keys)):
        attrs = dict(zip(keys, combo, strict=True))
        if tuple(sorted(attrs.items())) in existing:
            continue
        suffix = "-".join(_slug(v, 4) for v in combo)
        child_in = s.ProductIn(
            **{
                **s.ProductBase.model_validate(parent).model_dump(),
                "name": f"{parent.name} ({' / '.join(combo)})",
                "selling_price": data.selling_price if data.selling_price is not None else parent.selling_price,
            },
            sku=_unique_sku(db, org_id, f"{parent.sku}-{suffix}"),
            product_type="standard",
            track_inventory=True,
            variant_attributes=attrs,
            generate_barcode=data.generate_barcodes,
        )
        created.append(create_product(db, ctx, child_in, parent=parent, is_demo=parent.is_demo))
    audit.record(
        db, "product.variants_generated", ctx=ctx, entity_type="product", entity_id=parent.id, data={"count": len(created)}
    )
    return created


def price_history(db: Session, org_id: uuid.UUID, pid: uuid.UUID) -> list[PriceHistory]:
    return list(
        db.scalars(
            select(PriceHistory)
            .where(PriceHistory.org_id == org_id, PriceHistory.product_id == pid)
            .order_by(PriceHistory.changed_at.desc())
        )
    )
