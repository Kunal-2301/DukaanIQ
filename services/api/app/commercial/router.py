from __future__ import annotations

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import Field

from app.commercial import entitlements, licensing, service
from app.core import ratelimit
from app.core.config import get_settings
from app.core.db import set_bypass
from app.core.deps import DB, AuthContext, OrgAuth, require_perm
from app.core.errors import Conflict
from app.core.schemas import Schema

router = APIRouter(tags=["commercial"])
ManageBilling = Annotated[AuthContext, Depends(require_perm("billing.subscription.manage"))]


# ------------------------------------------------------------------------------------------------ business (tenant)
@router.get("/billing/entitlements")
def my_entitlements(ctx: OrgAuth, db: DB) -> dict:
    """What this business's plan/licence allows, current usage and any warnings. Readable by every member."""
    return entitlements.report(db, ctx.require_org(), ctx.org.timezone if ctx.org else "Asia/Kolkata")


@router.get("/billing/subscription")
def my_subscription(ctx: ManageBilling, db: DB) -> dict:
    org = ctx.require_org()
    return {
        "subscription": service.subscription_dict(service.get_subscription(db, org)),
        "history": service.subscription_history(db, org),
        "commercial_model": get_settings().commercial_model,
        "payment": "Payments are arranged with the DukaanIQ team; online payment is not integrated yet.",
    }


@router.get("/billing/plans")
def public_plans(ctx: OrgAuth, db: DB) -> list[dict]:
    return [service.plan_dict(p) for p in service.list_plans(db, public_only=True)]


# ------------------------------------------------------------------------------------------------ licensing server
class ActivateIn(Schema):
    licence_key: str = Field(min_length=10, max_length=60)
    installation_id: str = Field(min_length=8, max_length=64)
    installation_name: str | None = Field(default=None, max_length=120)
    app_version: str | None = Field(default=None, max_length=20)
    fingerprint: str | None = Field(default=None, max_length=200)


class TokenIn(Schema):
    token: str = Field(min_length=20, max_length=8000)
    app_version: str | None = Field(default=None, max_length=20)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/licensing/activate")
def licensing_activate(body: ActivateIn, request: Request, db: DB) -> dict:
    """Called by a self-hosted installation (no user session; the licence key authenticates)."""
    ratelimit.hit(f"licensing:{_client_ip(request)}", get_settings().licensing_rate_limit_per_hour, 3600)
    set_bypass(db, True)  # no tenant session here: the licence key authenticates; actions are audited
    token = licensing.activate(
        db, body.licence_key, body.installation_id, body.installation_name, body.app_version, body.fingerprint
    )
    db.commit()
    return {"token": token}


@router.post("/licensing/refresh")
def licensing_refresh(body: TokenIn, request: Request, db: DB) -> dict:
    ratelimit.hit(f"licensing:{_client_ip(request)}", get_settings().licensing_rate_limit_per_hour * 3, 3600)
    set_bypass(db, True)  # the signed token authenticates
    token = licensing.refresh(db, body.token, body.app_version)
    db.commit()
    return {"token": token}


@router.post("/licensing/deactivate")
def licensing_deactivate(body: TokenIn, request: Request, db: DB) -> dict:
    ratelimit.hit(f"licensing:{_client_ip(request)}", get_settings().licensing_rate_limit_per_hour, 3600)
    set_bypass(db, True)
    licensing.deactivate(db, body.token)
    db.commit()
    return {"status": "deactivated"}


@router.post("/licensing/releases/latest")
def licensing_latest_release(body: dict[str, Any], db: DB) -> dict:
    token = body.get("token") if isinstance(body.get("token"), str) else None
    channel = str(body["channel"]) if body.get("channel") in ("stable", "beta") else "stable"
    set_bypass(db, True)
    return licensing.latest_release(db, channel, token)


# ------------------------------------------------------------------------------------------------ this installation
def _licence_mode() -> None:
    if get_settings().commercial_model != "licence":
        raise Conflict("This server runs on a subscription, not a licence", code="not_licence_mode")


class LocalActivateIn(Schema):
    licence_key: str = Field(min_length=10, max_length=60)
    installation_name: str | None = Field(default=None, max_length=120)


class InstallTokenIn(Schema):
    token: str = Field(min_length=20, max_length=8000)


@router.get("/licence/status")
def licence_status(ctx: OrgAuth, db: DB) -> dict:
    _licence_mode()
    out = licensing.local_status(db)
    db.commit()  # persists the generated installation id on first access
    return out


@router.post("/licence/activate")
def licence_activate(body: LocalActivateIn, ctx: ManageBilling, db: DB) -> dict:
    _licence_mode()
    with httpx.Client() as client:
        out = licensing.activate_online(
            db, body.licence_key, body.installation_name, client, actor_id=ctx.user_id, org_id=ctx.org_id
        )
    db.commit()
    return out


@router.post("/licence/install-token")
def licence_install_token(body: InstallTokenIn, ctx: ManageBilling, db: DB) -> dict:
    """Offline activation: paste the token the vendor issued for this installation id."""
    _licence_mode()
    out = licensing.install_token(db, body.token, actor_id=ctx.user_id, org_id=ctx.org_id)
    db.commit()
    return out


@router.post("/licence/refresh")
def licence_refresh(ctx: ManageBilling, db: DB) -> dict:
    _licence_mode()
    try:
        with httpx.Client() as client:
            out = licensing.refresh_online(db, client)
    finally:
        db.commit()  # keep the recorded refresh error even when the call failed
    return out
