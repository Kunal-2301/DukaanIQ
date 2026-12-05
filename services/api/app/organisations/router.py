import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.deps import DB, Auth, AuthContext, OrgAuth, require_perm
from app.core.schemas import Message
from app.core.security import create_access_token
from app.organisations import schemas as s
from app.organisations import service
from app.organisations.verticals import VERTICALS

router = APIRouter(tags=["organisations"])
OrgManage = Annotated[AuthContext, Depends(require_perm("org.manage"))]
UsersManage = Annotated[AuthContext, Depends(require_perm("users.manage"))]
RolesManage = Annotated[AuthContext, Depends(require_perm("roles.manage"))]
StoresManage = Annotated[AuthContext, Depends(require_perm("stores.manage"))]


@router.get("/verticals", response_model=list[s.VerticalOut])
def verticals() -> list[s.VerticalOut]:
    return [s.VerticalOut(code=k, **v) for k, v in VERTICALS.items()]


@router.post("/orgs", response_model=s.OrgCreatedOut, status_code=201)
def create_org(data: s.OrgCreateIn, ctx: Auth, db: DB) -> s.OrgCreatedOut:
    org, store = service.create_organisation(db, ctx.user, data)
    db.commit()
    token = create_access_token(user_id=ctx.user_id, session_id=ctx.session_id, org_id=org.id)
    return s.OrgCreatedOut(org=s.OrgOut.model_validate(org), store=s.StoreOut.model_validate(store), access_token=token)


@router.get("/orgs/current", response_model=s.OrgOut)
def current_org(ctx: OrgAuth) -> s.OrgOut:
    return s.OrgOut.model_validate(ctx.org)


@router.patch("/orgs/current", response_model=s.OrgOut)
def update_org(data: s.OrgUpdateIn, ctx: OrgManage, db: DB) -> s.OrgOut:
    org = service.update_organisation(db, ctx, data)
    db.commit()
    return s.OrgOut.model_validate(org)


@router.put("/orgs/current/modules", response_model=s.OrgOut)
def set_modules(data: s.ModulesIn, ctx: OrgManage, db: DB) -> s.OrgOut:
    org = service.set_modules(db, ctx, data.enabled_modules)
    db.commit()
    return s.OrgOut.model_validate(org)


@router.post("/orgs/current/onboarding", response_model=s.OrgOut)
def onboarding_step(data: s.OnboardingStepIn, ctx: OrgManage, db: DB) -> s.OrgOut:
    org = service.complete_onboarding_step(db, ctx, data.step)
    db.commit()
    return s.OrgOut.model_validate(org)


@router.get("/stores", response_model=list[s.StoreOut])
def list_stores(ctx: OrgAuth, db: DB) -> list[s.StoreOut]:
    return [s.StoreOut.model_validate(x) for x in service.list_stores(db, ctx)]


@router.post("/stores", response_model=s.StoreOut, status_code=201)
def create_store(data: s.StoreIn, ctx: StoresManage, db: DB) -> s.StoreOut:
    st = service.create_store(db, ctx, data)
    db.commit()
    return s.StoreOut.model_validate(st)


@router.patch("/stores/{store_id}", response_model=s.StoreOut)
def update_store(store_id: uuid.UUID, data: s.StoreUpdateIn, ctx: StoresManage, db: DB) -> s.StoreOut:
    st = service.update_store(db, ctx, store_id, data)
    db.commit()
    return s.StoreOut.model_validate(st)


@router.get("/members", response_model=list[s.MemberOut])
def list_members(ctx: UsersManage, db: DB) -> list[s.MemberOut]:
    return [service.member_out(m) for m in service.list_members(db, ctx)]


@router.post("/members", response_model=s.MemberOut, status_code=201)
def invite_member(data: s.MemberInviteIn, ctx: UsersManage, db: DB) -> s.MemberOut:
    m = service.invite_member(db, ctx, data)
    db.commit()
    return service.member_out(m)


@router.patch("/members/{member_id}", response_model=s.MemberOut)
def update_member(member_id: uuid.UUID, data: s.MemberUpdateIn, ctx: UsersManage, db: DB) -> s.MemberOut:
    m = service.update_member(db, ctx, member_id, data)
    db.commit()
    return service.member_out(m)


@router.get("/roles", response_model=list[s.RoleOut])
def list_roles(ctx: OrgAuth, db: DB) -> list[s.RoleOut]:
    return [service.role_out(r) for r in service.list_roles(db, ctx)]


@router.post("/roles", response_model=s.RoleOut, status_code=201)
def create_role(data: s.RoleIn, ctx: RolesManage, db: DB) -> s.RoleOut:
    r = service.create_role(db, ctx, data)
    db.commit()
    return service.role_out(r)


@router.patch("/roles/{role_id}", response_model=s.RoleOut)
def update_role(role_id: uuid.UUID, data: s.RoleUpdateIn, ctx: RolesManage, db: DB) -> s.RoleOut:
    r = service.update_role(db, ctx, role_id, data)
    db.commit()
    return service.role_out(r)


@router.get("/permissions")
def list_permissions(ctx: OrgAuth) -> dict[str, str]:
    from app.identity.permissions import PERMISSIONS

    return PERMISSIONS


@router.get("/events", response_model=list[s.EventOut])
def list_events(
    ctx: OrgAuth, db: DB, start: Annotated[dt.date | None, Query()] = None, end: Annotated[dt.date | None, Query()] = None
) -> list[s.EventOut]:
    return [s.EventOut.model_validate(e) for e in service.list_events(db, ctx.require_org(), start, end)]


@router.post("/events", response_model=s.EventOut, status_code=201)
def create_event(data: s.EventIn, ctx: OrgManage, db: DB) -> s.EventOut:
    ev = service.create_event(db, ctx, data)
    db.commit()
    return s.EventOut.model_validate(ev)


@router.delete("/events/{event_id}", response_model=Message)
def delete_event(event_id: uuid.UUID, ctx: OrgManage, db: DB) -> Message:
    service.delete_event(db, ctx, event_id)
    db.commit()
    return Message(message="Deleted")


@router.get("/budgets", response_model=list[s.BudgetOut])
def list_budgets(ctx: OrgAuth, db: DB) -> list[s.BudgetOut]:
    """Purchasing budgets (weekly/monthly; used as the default limit of the reorder plan) and investment notes."""
    return [s.BudgetOut.model_validate(b) for b in service.list_budgets(db, ctx.require_org())]


@router.put("/budgets", response_model=Message)
def set_budget(data: s.BudgetIn, ctx: OrgManage, db: DB) -> Message:
    service.set_budget(db, ctx, data)
    db.commit()
    return Message(message="Saved")


@router.delete("/budgets/{budget_id}", response_model=Message)
def delete_budget(budget_id: uuid.UUID, ctx: OrgManage, db: DB) -> Message:
    service.delete_budget(db, ctx, budget_id)
    db.commit()
    return Message(message="Deleted")
