"""Business onboarding, stores, team members, roles and the local event calendar."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.db import set_bypass, set_tenant
from app.core.deps import AuthContext
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.ids import new_id
from app.core.security import hash_password
from app.identity.models import Membership, Permission, Role, RolePermission, User
from app.identity.permissions import PERMISSIONS, ROLE_TEMPLATES
from app.identity.service import normalise_email
from app.organisations import schemas as s
from app.organisations.models import BusinessEvent, DocumentSequence, Organisation, OrgBudget, Store
from app.organisations.verticals import COMMON_MODULES, VERTICALS, modules_for

# Other modules register callbacks to initialise per-org data (tax config, units, expense categories...).
# Keeps organisations free of imports from downstream domains (no circular dependencies).
OrgInitHook = Callable[[Session, Organisation, Store, s.OrgCreateIn], None]
_org_init_hooks: list[OrgInitHook] = []


def register_org_init_hook(fn: OrgInitHook) -> OrgInitHook:
    _org_init_hooks.append(fn)
    return fn


def sync_permission_catalogue(db: Session, *, grant_owner: bool = True) -> None:
    """Upsert the code-defined permission catalogue and grant new permissions to every owner role.
    Edge servers only upsert the catalogue: role grants are central data and arrive from the cloud."""
    for code, desc in PERMISSIONS.items():
        db.execute(
            pg_insert(Permission)
            .values(code=code, description=desc)
            .on_conflict_do_update(index_elements=["code"], set_={"description": desc})
        )
    if not grant_owner:
        return
    set_bypass(db, True)
    try:
        for role in db.scalars(select(Role).where(Role.code == "owner", Role.is_system.is_(True))):
            have = {rp.permission_code for rp in role.permissions}
            for code in PERMISSIONS.keys() - have:
                role.permissions.append(RolePermission(org_id=role.org_id, permission_code=code))
        db.flush()
    finally:
        set_bypass(db, False)


def _seed_roles(db: Session, org_id: uuid.UUID) -> dict[str, Role]:
    roles: dict[str, Role] = {}
    for code, tpl in ROLE_TEMPLATES.items():
        role = Role(org_id=org_id, code=code, name=tpl["name"], is_system=True, limits=dict(tpl["limits"]))
        role.permissions = [RolePermission(org_id=org_id, permission_code=p) for p in sorted(tpl["permissions"])]
        db.add(role)
        roles[code] = role
    db.flush()
    return roles


def create_organisation(db: Session, user: User, data: s.OrgCreateIn) -> tuple[Organisation, Store]:
    org_id = new_id()
    # Must be set before inserting tenant rows so the RLS WITH CHECK clause accepts them.
    set_tenant(db, org_id, user_id=user.id)
    org = Organisation(
        id=org_id,
        name=data.name.strip(),
        legal_name=data.legal_name,
        business_type=data.business_type,
        business_category=data.business_category,
        enabled_modules=modules_for(data.business_type),
        address_line=data.address_line,
        city=data.city,
        state=data.state,
        state_code=data.state_code,
        pincode=data.pincode,
        phone=data.phone,
        email=data.email,
        timezone=data.timezone,
        currency=data.currency,
        operating_hours=data.operating_hours,
        planning_info={**data.planning_info, "number_of_branches": data.number_of_branches},
        is_demo=data.is_demo,
        created_by=user.id,
        onboarding_completed_steps=["profile"],
    )
    db.add(org)
    db.flush()
    roles = _seed_roles(db, org_id)
    db.add(Membership(org_id=org_id, user_id=user.id, role_id=roles["owner"].id))
    store = Store(
        org_id=org_id,
        name=data.store_name or data.name,
        code="MAIN",
        address_line=data.address_line,
        city=data.city,
        state=data.state,
        state_code=data.state_code,
        pincode=data.pincode,
        phone=data.phone,
    )
    db.add(store)
    db.flush()
    for hook in _org_init_hooks:
        hook(db, org, store, data)
    audit.record(
        db,
        "org.created",
        org_id=org_id,
        user_id=user.id,
        entity_type="organisation",
        entity_id=org_id,
        data={"business_type": data.business_type, "is_demo": data.is_demo},
    )
    return org, store


def update_organisation(db: Session, ctx: AuthContext, data: s.OrgUpdateIn) -> Organisation:
    org = ctx.org
    assert org is not None
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(org, k, v)
    audit.record(db, "org.updated", ctx=ctx, entity_type="organisation", entity_id=org.id, data={"fields": sorted(changes)})
    return org


def set_modules(db: Session, ctx: AuthContext, modules: list[str]) -> Organisation:
    org = ctx.org
    assert org is not None
    allowed = set(COMMON_MODULES) | {m for v in VERTICALS.values() for m in v["modules"]}
    unknown = set(modules) - allowed
    if unknown:
        raise ValidationFailed("Unknown modules", details={"unknown": sorted(unknown)})
    org.enabled_modules = sorted(set(modules) | {"pos", "products", "inventory", "sales"})
    audit.record(
        db,
        "org.modules_changed",
        ctx=ctx,
        entity_type="organisation",
        entity_id=org.id,
        data={"modules": ",".join(org.enabled_modules)},
    )
    return org


def complete_onboarding_step(db: Session, ctx: AuthContext, step: str) -> Organisation:
    org = ctx.org
    assert org is not None
    steps = list(org.onboarding_completed_steps or [])
    if step not in steps:
        steps.append(step)
    org.onboarding_completed_steps = steps
    if step == "done":
        org.onboarding_status = "completed"
    return org


# ---------------------------------------------------------------- stores
def list_stores(db: Session, ctx: AuthContext) -> list[Store]:
    stores = db.scalars(select(Store).where(Store.org_id == ctx.org_id).order_by(Store.created_at))
    return [st for st in stores if ctx.store_allowed(st.id)]


def get_store(db: Session, org_id: uuid.UUID, store_id: uuid.UUID) -> Store:
    st = db.scalar(select(Store).where(Store.id == store_id, Store.org_id == org_id))
    if not st:
        raise NotFound("Store not found")
    return st


def create_store(db: Session, ctx: AuthContext, data: s.StoreIn) -> Store:
    from app.commercial import entitlements

    current = (
        db.scalar(select(func.count()).select_from(Store).where(Store.org_id == ctx.org_id, Store.is_active.is_(True))) or 0
    )
    entitlements.check_limit(db, ctx.require_org(), "branches", current)
    if db.scalar(select(Store.id).where(Store.org_id == ctx.org_id, Store.code == data.code.upper())):
        raise Conflict("A store with this code already exists")
    st = Store(org_id=ctx.org_id, **{**data.model_dump(), "code": data.code.upper()})
    db.add(st)
    db.flush()
    audit.record(db, "store.created", ctx=ctx, store_id=st.id, entity_type="store", entity_id=st.id)
    return st


def update_store(db: Session, ctx: AuthContext, store_id: uuid.UUID, data: s.StoreUpdateIn) -> Store:
    st = get_store(db, ctx.require_org(), store_id)
    if data.is_active and not st.is_active:
        from app.commercial import entitlements

        current = (
            db.scalar(select(func.count()).select_from(Store).where(Store.org_id == st.org_id, Store.is_active.is_(True)))
            or 0
        )
        entitlements.check_limit(db, st.org_id, "branches", current)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(st, k, v)
    audit.record(db, "store.updated", ctx=ctx, store_id=st.id, entity_type="store", entity_id=st.id)
    return st


def next_document_number(
    db: Session, org_id: uuid.UUID, store: Store, doc_type: str, prefix: str, on: dt.date | None = None
) -> str:
    """Gap-free per-store, per-financial-year numbering (Indian FY Apr–Mar). Row lock serialises concurrent callers."""
    on = on or dt.date.today()
    fy_start = on.year if on.month >= 4 else on.year - 1
    fy = f"{fy_start}-{str(fy_start + 1)[-2:]}"
    stmt = (
        pg_insert(DocumentSequence)
        .values(org_id=org_id, store_id=store.id, doc_type=doc_type, fiscal_year=fy, prefix=prefix, next_value=1)
        .on_conflict_do_nothing(index_elements=["store_id", "doc_type", "fiscal_year"])
    )
    db.execute(stmt)
    seq = db.scalar(
        select(DocumentSequence)
        .where(
            DocumentSequence.store_id == store.id, DocumentSequence.doc_type == doc_type, DocumentSequence.fiscal_year == fy
        )
        .with_for_update()
    )
    assert seq is not None
    n = seq.next_value
    seq.next_value = n + 1
    return f"{seq.prefix}{store.code}/{fy[2:4]}{fy[-2:]}/{n:05d}"


# ---------------------------------------------------------------- members & roles
def _role_by_code(db: Session, org_id: uuid.UUID, code: str) -> Role:
    role = db.scalar(select(Role).where(Role.org_id == org_id, Role.code == code))
    if not role:
        raise NotFound(f"Role '{code}' not found")
    return role


def member_out(m: Membership) -> s.MemberOut:
    return s.MemberOut(
        id=m.id,
        user_id=m.user_id,
        email=m.user.email,
        full_name=m.user.full_name,
        role_code=m.role.code,
        role_name=m.role.name,
        store_ids=[str(x) for x in m.store_ids] if m.store_ids is not None else None,
        status=m.status,
    )


def list_members(db: Session, ctx: AuthContext) -> list[Membership]:
    return list(db.scalars(select(Membership).where(Membership.org_id == ctx.org_id).order_by(Membership.created_at)))


def invite_member(db: Session, ctx: AuthContext, data: s.MemberInviteIn) -> Membership:
    org_id = ctx.require_org()
    role = _role_by_code(db, org_id, data.role_code)
    if role.code == "owner" and ctx.role_code != "owner":
        raise Forbidden("Only an owner can add another owner")
    email = normalise_email(data.email)
    user = db.scalar(select(User).where(User.email == email))
    if not user:
        user = User(email=email, full_name=data.full_name, password_hash=hash_password(data.temporary_password))
        db.add(user)
        db.flush()
    if db.scalar(select(Membership.id).where(Membership.org_id == org_id, Membership.user_id == user.id)):
        raise Conflict("This person is already a member")
    from app.commercial import entitlements

    active = (
        db.scalar(
            select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.status == "active")
        )
        or 0
    )
    entitlements.check_limit(db, org_id, "employees", active)
    for sid in data.store_ids or []:
        get_store(db, org_id, sid)
    m = Membership(
        org_id=org_id,
        user_id=user.id,
        role_id=role.id,
        store_ids=[str(x) for x in data.store_ids] if data.store_ids else None,
    )
    db.add(m)
    db.flush()
    db.refresh(m)
    audit.record(
        db, "member.added", ctx=ctx, entity_type="membership", entity_id=m.id, data={"email": email, "role": role.code}
    )
    return m


def update_member(db: Session, ctx: AuthContext, member_id: uuid.UUID, data: s.MemberUpdateIn) -> Membership:
    org_id = ctx.require_org()
    m = db.scalar(select(Membership).where(Membership.id == member_id, Membership.org_id == org_id))
    if not m:
        raise NotFound("Member not found")
    if m.user_id == ctx.user_id and (
        data.status == "disabled" or (data.role_code and data.role_code != "owner" and ctx.role_code == "owner")
    ):
        raise ValidationFailed("You cannot disable or demote yourself")
    if m.role.code == "owner" and ctx.role_code != "owner":
        raise Forbidden("Only an owner can change another owner")
    if data.role_code:
        role = _role_by_code(db, org_id, data.role_code)
        if role.code == "owner" and ctx.role_code != "owner":
            raise Forbidden("Only an owner can grant owner role")
        m.role_id = role.id
    if data.all_stores:
        m.store_ids = None
    elif data.store_ids is not None:
        for sid in data.store_ids:
            get_store(db, org_id, sid)
        m.store_ids = [str(x) for x in data.store_ids]
    if data.status:
        if data.status == "active" and m.status != "active":
            from app.commercial import entitlements

            active = (
                db.scalar(
                    select(func.count())
                    .select_from(Membership)
                    .where(Membership.org_id == m.org_id, Membership.status == "active")
                )
                or 0
            )
            entitlements.check_limit(db, m.org_id, "employees", active)
        m.status = data.status
    db.flush()
    db.refresh(m)
    audit.record(
        db,
        "member.updated",
        ctx=ctx,
        entity_type="membership",
        entity_id=m.id,
        data=data.model_dump(exclude_unset=True, mode="json"),
    )
    return m


def role_out(r: Role) -> s.RoleOut:
    return s.RoleOut(
        id=r.id,
        code=r.code,
        name=r.name,
        description=r.description,
        is_system=r.is_system,
        limits=r.limits or {},
        permissions=sorted(p.permission_code for p in r.permissions),
    )


def list_roles(db: Session, ctx: AuthContext) -> list[Role]:
    return list(db.scalars(select(Role).where(Role.org_id == ctx.org_id).order_by(Role.is_system.desc(), Role.name)))


def _validate_perms(perms: list[str]) -> list[str]:
    bad = set(perms) - set(PERMISSIONS)
    if bad:
        raise ValidationFailed("Unknown permissions", details={"unknown": sorted(bad)})
    return sorted(set(perms))


def create_role(db: Session, ctx: AuthContext, data: s.RoleIn) -> Role:
    org_id = ctx.require_org()
    if db.scalar(select(Role.id).where(Role.org_id == org_id, Role.code == data.code)):
        raise Conflict("Role code already exists")
    role = Role(org_id=org_id, code=data.code, name=data.name, description=data.description, limits=data.limits)
    role.permissions = [RolePermission(org_id=org_id, permission_code=p) for p in _validate_perms(data.permissions)]
    db.add(role)
    db.flush()
    audit.record(db, "role.created", ctx=ctx, entity_type="role", entity_id=role.id, data={"code": data.code})
    return role


def update_role(db: Session, ctx: AuthContext, role_id: uuid.UUID, data: s.RoleUpdateIn) -> Role:
    org_id = ctx.require_org()
    role = db.scalar(select(Role).where(Role.id == role_id, Role.org_id == org_id))
    if not role:
        raise NotFound("Role not found")
    if role.code == "owner":
        raise ValidationFailed("The owner role always has every permission")
    if data.name is not None:
        role.name = data.name
    if data.description is not None:
        role.description = data.description
    if data.limits is not None:
        role.limits = data.limits
    if data.permissions is not None:
        role.permissions = [RolePermission(org_id=org_id, permission_code=p) for p in _validate_perms(data.permissions)]
    db.flush()
    audit.record(
        db,
        "role.updated",
        ctx=ctx,
        entity_type="role",
        entity_id=role.id,
        data={"permissions": ",".join(data.permissions or [])},
    )
    return role


# ---------------------------------------------------------------- events & budgets
def list_events(db: Session, org_id: uuid.UUID, start: dt.date | None, end: dt.date | None) -> list[BusinessEvent]:
    q = select(BusinessEvent).where(BusinessEvent.org_id == org_id)
    if start:
        q = q.where(BusinessEvent.end_date >= start)
    if end:
        q = q.where(BusinessEvent.start_date <= end)
    return list(db.scalars(q.order_by(BusinessEvent.start_date)))


def create_event(db: Session, ctx: AuthContext, data: s.EventIn) -> BusinessEvent:
    org_id = ctx.require_org()
    if data.store_id:
        get_store(db, org_id, data.store_id)
    ev = BusinessEvent(org_id=org_id, source="owner", **data.model_dump())
    db.add(ev)
    db.flush()
    return ev


def delete_event(db: Session, ctx: AuthContext, event_id: uuid.UUID) -> None:
    ev = db.scalar(select(BusinessEvent).where(BusinessEvent.id == event_id, BusinessEvent.org_id == ctx.org_id))
    if not ev:
        raise NotFound("Event not found")
    db.delete(ev)


def list_budgets(db: Session, org_id: uuid.UUID) -> list[OrgBudget]:
    return list(
        db.scalars(select(OrgBudget).where(OrgBudget.org_id == org_id).order_by(OrgBudget.kind, OrgBudget.created_at))
    )


def delete_budget(db: Session, ctx: AuthContext, budget_id: uuid.UUID) -> None:
    b = db.get(OrgBudget, budget_id)
    if not b or b.org_id != ctx.require_org():
        raise NotFound("Budget not found")
    audit.record(
        db,
        "budget.deleted",
        ctx=ctx,
        entity_type="org_budget",
        entity_id=b.id,
        data={"kind": b.kind, "amount": str(b.amount)},
    )
    db.delete(b)


def set_budget(db: Session, ctx: AuthContext, data: s.BudgetIn) -> OrgBudget:
    org_id = ctx.require_org()
    b = db.scalar(
        select(OrgBudget).where(
            OrgBudget.org_id == org_id,
            OrgBudget.kind == data.kind,
            OrgBudget.store_id == data.store_id if data.store_id else OrgBudget.store_id.is_(None),
        )
    )
    if not b:
        b = OrgBudget(org_id=org_id, kind=data.kind, store_id=data.store_id, amount=data.amount, notes=data.notes)
        db.add(b)
    else:
        b.amount, b.notes = data.amount, data.notes
    db.flush()
    audit.record(
        db, "budget.set", ctx=ctx, entity_type="org_budget", entity_id=b.id, data={"kind": b.kind, "amount": str(b.amount)}
    )
    return b
