from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.core.deps import DB, Auth
from app.core.ratelimit import hit
from app.core.schemas import Message
from app.identity import service
from app.identity.schemas import (
    LoginIn,
    MeOut,
    PasswordChangeIn,
    ProfileIn,
    RefreshIn,
    RegisterIn,
    SwitchOrgIn,
    TokenOut,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/register", response_model=TokenOut, status_code=201)
def register(data: RegisterIn, request: Request, db: DB) -> TokenOut:
    hit(f"register:{_ip(request)}", get_settings().login_rate_limit_per_minute)
    user = service.register_user(db, data)
    out = service.issue_tokens(db, user, None, device=None, ip=_ip(request), ua=request.headers.get("user-agent"))
    db.commit()
    return out


@router.post("/login", response_model=TokenOut)
def login(data: LoginIn, request: Request, db: DB) -> TokenOut:
    limit = get_settings().login_rate_limit_per_minute
    hit(f"login:{_ip(request)}", limit * 3)
    hit(f"login:{data.email.lower()}", limit)
    out = service.login(
        db, data.email, data.password, device=data.device_label, ip=_ip(request), ua=request.headers.get("user-agent")
    )
    db.commit()
    return out


@router.post("/refresh", response_model=TokenOut)
def refresh(data: RefreshIn, db: DB) -> TokenOut:
    out = service.refresh(db, data.refresh_token)
    db.commit()
    return out


@router.post("/logout", response_model=Message)
def logout(ctx: Auth, db: DB) -> Message:
    service.logout(db, ctx.session_id)
    db.commit()
    return Message(message="Logged out")


@router.post("/switch-org", response_model=TokenOut)
def switch_org(data: SwitchOrgIn, ctx: Auth, db: DB) -> TokenOut:
    token = service.switch_org(db, ctx.user, ctx.session_id, data.org_id)
    s = get_settings()
    # Refresh token is unchanged; only a new access token carrying the org claim is issued.
    return TokenOut(access_token=token, refresh_token="", expires_in=s.access_token_minutes * 60, active_org_id=data.org_id)


@router.get("/me", response_model=MeOut)
def me(ctx: Auth, db: DB) -> MeOut:
    return MeOut(
        user=UserOut.model_validate(ctx.user),
        memberships=service.memberships_for(db, ctx.user_id),
        active_org_id=ctx.org_id,
        permissions=sorted(ctx.permissions),
        role_code=ctx.role_code,
        enabled_modules=list(ctx.org.enabled_modules) if ctx.org else [],
    )


@router.patch("/me", response_model=UserOut)
def update_me(data: ProfileIn, ctx: Auth, db: DB) -> UserOut:
    user = service.update_profile(db, ctx.user, data)
    db.commit()
    return UserOut.model_validate(user)


@router.post("/change-password", response_model=Message)
def change_password(data: PasswordChangeIn, request: Request, ctx: Auth, db: DB) -> Message:
    """Change your own password (e.g. the temporary one you were invited with). Other devices are signed out."""
    hit(f"pwchange:{ctx.user_id}", get_settings().login_rate_limit_per_minute)
    n = service.change_password(db, ctx.user, ctx.session_id, data.current_password, data.new_password, _ip(request))
    db.commit()
    return Message(message=f"Password changed. Signed out {n} other session(s).")
