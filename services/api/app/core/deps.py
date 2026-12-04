"""Request dependencies: DB session, authentication, tenant + store context and permission checks.

The tenant is never taken from the client on trust: `X-Org-Id` (or the token's `org` claim) is validated against an
active membership for the authenticated user, and `X-Store-Id` against the org's stores and the membership's store
restrictions. The resolved org id is then pushed into the DB session so PostgreSQL RLS applies.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import set_tenant, utcnow
from app.core.errors import Forbidden, NotFound, Unauthorized, ValidationFailed
from app.core.security import decode_access_token
from app.identity.models import AuthSession, Membership, User
from app.organisations.models import Organisation, Store


def get_db(request: Request) -> Iterator[Session]:
    session = request.app.state.db.session()
    try:
        yield session
    finally:
        # Routers commit explicitly; anything not committed is rolled back here.
        session.close()


DB = Annotated[Session, Depends(get_db)]


@dataclass
class AuthContext:
    user: User
    session_id: uuid.UUID
    org_id: uuid.UUID | None = None
    org: Organisation | None = None
    membership: Membership | None = None
    role_code: str | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)
    limits: dict[str, Any] = field(default_factory=dict)
    ip: str | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    def has(self, perm: str) -> bool:
        return perm in self.permissions

    def require(self, *perms: str) -> None:
        missing = [p for p in perms if p not in self.permissions]
        if missing:
            raise Forbidden("You do not have permission for this action", details={"missing": missing})

    def require_org(self) -> uuid.UUID:
        if not self.org_id:
            raise Forbidden("Select a business first", code="no_org_context")
        return self.org_id

    @property
    def tenant_id(self) -> uuid.UUID:
        """The current organisation id; only for org-scoped routes (raises if no business is selected)."""
        return self.require_org()

    @property
    def tenant(self) -> Organisation:
        """The current organisation; only for org-scoped routes (raises if no business is selected)."""
        if self.org is None:
            raise Forbidden("Select a business first", code="no_org_context")
        return self.org

    def limit_decimal(self, key: str) -> Decimal | None:
        v = self.limits.get(key)
        return Decimal(str(v)) if v not in (None, "") else None

    def store_allowed(self, store_id: uuid.UUID) -> bool:
        if not self.membership or self.membership.store_ids is None:
            return True
        return str(store_id) in {str(s) for s in self.membership.store_ids}


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise Unauthorized("Authentication required")
    return auth[7:].strip()


def get_auth(
    request: Request,
    db: DB,
    x_org_id: Annotated[str | None, Header()] = None,
) -> AuthContext:
    payload = decode_access_token(_bearer(request))
    user_id = uuid.UUID(payload["sub"])
    session_id = uuid.UUID(payload["sid"])
    set_tenant(db, None, user_id=user_id)

    sess = db.get(AuthSession, session_id)
    if not sess or sess.revoked_at is not None or sess.expires_at < utcnow() or sess.user_id != user_id:
        raise Unauthorized("Session is no longer valid", code="session_revoked")
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise Unauthorized("Account disabled")

    ctx = AuthContext(user=user, session_id=session_id, ip=request.client.host if request.client else None)
    org_raw = x_org_id or payload.get("org")
    if org_raw:
        try:
            org_id = uuid.UUID(str(org_raw))
        except ValueError as e:
            raise ValidationFailed("Invalid organisation id") from e
        # Membership lookup is permitted by the memberships RLS policy (user_id = app.current_user_id).
        m = db.scalar(select(Membership).where(Membership.org_id == org_id, Membership.user_id == user_id))
        if not m or m.status != "active":
            raise Forbidden("You are not a member of this business", code="not_a_member")
        set_tenant(db, org_id, user_id=user_id)
        org = db.get(Organisation, org_id)
        if not org:
            raise Forbidden("Business not found", code="not_a_member")
        if org.status == "suspended":
            raise Forbidden("This business account is suspended", code="org_suspended")
        ctx.org_id, ctx.org, ctx.membership = org_id, org, m
        ctx.role_code = m.role.code
        ctx.permissions = frozenset(rp.permission_code for rp in m.role.permissions)
        ctx.limits = dict(m.role.limits or {})
    request.state.auth = ctx
    return ctx


Auth = Annotated[AuthContext, Depends(get_auth)]


def require_perm(*perms: str) -> Callable[..., AuthContext]:
    def _dep(ctx: Auth) -> AuthContext:
        ctx.require_org()
        ctx.require(*perms)
        return ctx

    _dep.permissions = perms  # type: ignore[attr-defined]  # read by the API reference generator
    return _dep


def org_ctx(ctx: Auth) -> AuthContext:
    ctx.require_org()
    return ctx


OrgAuth = Annotated[AuthContext, Depends(org_ctx)]


def require_platform_role(*roles: str) -> Callable[..., AuthContext]:
    def _dep(ctx: Auth) -> AuthContext:
        if ctx.user.platform_role not in roles:
            raise Forbidden("Platform administrator access required")
        return ctx

    _dep.platform_roles = roles  # type: ignore[attr-defined]
    return _dep


@dataclass
class StoreContext:
    auth: AuthContext
    store: Store

    @property
    def org_id(self) -> uuid.UUID:
        return self.store.org_id

    @property
    def store_id(self) -> uuid.UUID:
        return self.store.id

    @property
    def org(self) -> Organisation:
        return self.auth.tenant


def get_store_ctx(
    ctx: OrgAuth,
    db: DB,
    x_store_id: Annotated[str | None, Header()] = None,
) -> StoreContext:
    """Resolve the active store. Header is validated; if absent and the user can access exactly one store, use it."""
    if x_store_id:
        try:
            sid = uuid.UUID(x_store_id)
        except ValueError as e:
            raise ValidationFailed("Invalid store id") from e
        store = db.scalar(select(Store).where(Store.id == sid, Store.org_id == ctx.org_id))
        if not store:
            raise NotFound("Store not found")
    else:
        stores = [
            s
            for s in db.scalars(select(Store).where(Store.org_id == ctx.org_id, Store.is_active.is_(True)))
            if ctx.store_allowed(s.id)
        ]
        if len(stores) != 1:
            raise ValidationFailed("Select a store (X-Store-Id header)", code="store_required")
        store = stores[0]
    if not ctx.store_allowed(store.id):
        raise Forbidden("You do not have access to this store")
    return StoreContext(auth=ctx, store=store)


StoreCtx = Annotated[StoreContext, Depends(get_store_ctx)]


def store_perm(*perms: str) -> Callable[..., StoreContext]:
    def _dep(sc: StoreCtx) -> StoreContext:
        sc.auth.require(*perms)
        return sc

    _dep.permissions = perms  # type: ignore[attr-defined]
    return _dep
