import datetime as dt
import uuid
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import PlainTextResponse

from app.core.deps import DB, StoreContext, store_perm
from app.core.observability import POS_FAILURES
from app.sales import receipts, service
from app.sales import schemas as s

router = APIRouter(tags=["sales"])
Create = Annotated[StoreContext, Depends(store_perm("sales.create"))]
View = Annotated[StoreContext, Depends(store_perm("sales.view"))]
Return = Annotated[StoreContext, Depends(store_perm("sales.return"))]
Cancel = Annotated[StoreContext, Depends(store_perm("sales.cancel"))]
Register = Annotated[StoreContext, Depends(store_perm("register.manage"))]


@router.get("/pos/catalogue", response_model=list[s.PosProductOut])
def catalogue(sc: Create, db: DB) -> list[s.PosProductOut]:
    return service.pos_catalogue(db, sc.store)


@router.get("/pos/offers", response_model=s.PosOffersOut)
def pos_offers(sc: Create, db: DB) -> s.PosOffersOut:
    return service.pos_offers(db, sc.store)


@router.get("/pos/customer", response_model=s.PosCustomerOut)
def pos_customer(sc: Create, db: DB, phone: Annotated[str, Query(pattern=r"^\+?[0-9]{10,13}$")]) -> s.PosCustomerOut:
    """The customer with this phone number, with their points (for spending them on a bill). 404 when unknown."""
    return s.PosCustomerOut.model_validate(service.pos_customer(db, sc.store, phone))


@router.post("/sales", response_model=s.SaleCreatedOut, status_code=201)
def create_sale(data: s.SaleIn, sc: Create, db: DB, response: Response) -> s.SaleCreatedOut:
    try:
        sale, replayed, warnings = service.create_sale(db, sc.auth, sc.store, data)
        db.commit()
    except Exception as e:
        POS_FAILURES.labels(type(e).__name__).inc()
        raise
    if replayed:
        response.status_code = 200
    out = s.SaleCreatedOut.model_validate(sale)
    out.replayed, out.warnings = replayed, warnings
    return out


@router.get("/sales")
def list_sales(
    sc: View,
    db: DB,
    start: dt.datetime | None = None,
    end: dt.datetime | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: Annotated[int, Query(le=200)] = 50,
    offset: int = 0,
) -> dict:
    rows, total = service.list_sales(db, sc.store, start=start, end=end, status=status, q=q, limit=limit, offset=offset)
    items = []
    for r in rows:
        o = s.SaleListOut.model_validate(r)
        o.payment_methods = sorted({p.method for p in r.payments})
        items.append(o)
    return {"items": items, "total": total}


@router.get("/sales/summary")
def summary(sc: View, db: DB, day: dt.date | None = None) -> dict:
    tz = sc.store.timezone or (sc.auth.org.timezone if sc.auth.org else "Asia/Kolkata")
    return service.daily_summary(db, sc.store, day or dt.datetime.now(ZoneInfo(tz)).date(), tz)


@router.get("/sales/{sale_id}", response_model=s.SaleOut)
def get_sale(sale_id: uuid.UUID, sc: View, db: DB) -> s.SaleOut:
    return s.SaleOut.model_validate(service.get_sale(db, sc.org_id, sale_id))


@router.get("/sales/{sale_id}/receipt")
def receipt(
    sale_id: uuid.UUID,
    sc: View,
    db: DB,
    format: Literal["json", "text", "pdf"] = "json",
    width: Annotated[int, Query(ge=58, le=80)] = 58,
):
    data = receipts.receipt_data(db, service.get_sale(db, sc.org_id, sale_id))
    if format == "text":
        return PlainTextResponse(receipts.text_receipt(data, width))
    if format == "pdf":
        return Response(
            receipts.pdf_invoice(data),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{data["bill_number"].replace("/", "-")}.pdf"'},
        )
    return data


@router.post("/sales/{sale_id}/void", response_model=s.SaleOut)
def void(sale_id: uuid.UUID, data: s.VoidIn, sc: Cancel, db: DB) -> s.SaleOut:
    sale = service.void_sale(db, sc.auth, sc.store, sale_id, data.reason)
    db.commit()
    return s.SaleOut.model_validate(sale)


@router.post("/sales/{sale_id}/returns", response_model=s.ReturnOut, status_code=201)
def create_return(sale_id: uuid.UUID, data: s.ReturnIn, sc: Return, db: DB) -> s.ReturnOut:
    ret = service.process_return(db, sc.auth, sc.store, sale_id, data)
    db.commit()
    return s.ReturnOut.model_validate(ret)


@router.get("/registers", response_model=list[s.RegisterOut])
def registers(sc: Register, db: DB) -> list[s.RegisterOut]:
    return service.list_registers(db, sc.store)


@router.post("/registers", response_model=s.RegisterOut, status_code=201)
def create_register(data: s.RegisterIn, sc: Register, db: DB) -> s.RegisterOut:
    r = service.create_register(db, sc.store, data.name)
    db.commit()
    return s.RegisterOut(id=r.id, name=r.name, is_active=r.is_active)


@router.post("/register-sessions", response_model=s.SessionOut, status_code=201)
def open_session(data: s.OpenSessionIn, sc: Register, db: DB) -> s.SessionOut:
    rs = service.open_session(db, sc.auth, sc.store, data.register_id, data.opening_float)
    db.commit()
    return s.SessionOut.model_validate(rs)


@router.get("/register-sessions/{sid}")
def session_status(sid: uuid.UUID, sc: Register, db: DB) -> dict:
    rs = service._get_session(db, sc.store, sid)
    out = s.SessionOut.model_validate(rs).model_dump(mode="json")
    out["live_totals"] = service.session_totals(db, rs) if rs.status == "open" else rs.totals
    return out


@router.post("/register-sessions/{sid}/cash", status_code=201)
def cash_move(sid: uuid.UUID, data: s.CashMoveIn, sc: Register, db: DB) -> dict:
    cm = service.cash_move(db, sc.auth, sc.store, sid, data)
    db.commit()
    return {"id": str(cm.id)}


@router.post("/register-sessions/{sid}/close", response_model=s.SessionOut)
def close_session(sid: uuid.UUID, data: s.CloseSessionIn, sc: Register, db: DB) -> s.SessionOut:
    rs = service.close_session(db, sc.auth, sc.store, sid, data.counted_cash, data.notes)
    db.commit()
    return s.SessionOut.model_validate(rs)
