"""Authentication and session lifecycle."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.core.config import get_settings
from app.core.db import set_tenant, utcnow
from app.core.errors import Conflict, Forbidden, Unauthorized, ValidationFailed
from app.core.security import (
    burn_password_check,
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)
from app.identity.models import AuthSession, Membership, User
from app.identity.schemas import MembershipOut, ProfileIn, RegisterIn, TokenOut
from app.organisations.models import Organisation

MAX_FAILED_LOGINS = 5
LOCKOUT = dt.timedelta(minutes=15)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def register_user(db: Session, data: RegisterIn, *, platform_role: str | None = None) -> User:
    email = normalise_email(data.email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise Conflict("An account with this email already exists", code="email_taken")
    user = User(
        email=email,
        full_name=data.full_name.strip(),
        phone=data.phone,
        password_hash=hash_password(data.password),
        preferred_language=data.preferred_language,
        platform_role=platform_role,
    )
    db.add(user)
    db.flush()
    audit.record(db, "user.registered", user_id=user.id, entity_type="user", entity_id=user.id)
    return user


def issue_tokens(
    db: Session, user: User, org_id: uuid.UUID | None, *, device: str | None, ip: str | None, ua: str | None
) -> TokenOut:
    s = get_settings()
    token, token_hash = new_refresh_token()
    now = utcnow()
    sess = AuthSession(
        user_id=user.id,
        refresh_token_hash=token_hash,
        device_label=device,
        ip_address=ip,
        user_agent=(ua or "")[:300],
        created_at=now,
        last_used_at=now,
        expires_at=now + dt.timedelta(days=s.refresh_token_days),
    )
    db.add(sess)
    db.flush()
    return TokenOut(
        access_token=create_access_token(user_id=user.id, session_id=sess.id, org_id=org_id),
        refresh_token=token,
        expires_in=s.access_token_minutes * 60,
        active_org_id=org_id,
    )


def memberships_for(db: Session, user_id: uuid.UUID) -> list[MembershipOut]:
    set_tenant(db, db.info.get("org_id"), user_id=user_id)
    rows = db.execute(
        select(Membership, Organisation)
        .join(Organisation, Organisation.id == Membership.org_id)
        .where(Membership.user_id == user_id, Membership.status == "active")
        .order_by(Organisation.name)
    ).all()
    return [
        MembershipOut(
            org_id=o.id,
            org_name=o.name,
            business_type=o.business_type,
            role_code=m.role.code,
            role_name=m.role.name,
            is_demo=o.is_demo,
            onboarding_status=o.onboarding_status,
        )
        for m, o in rows
    ]


def login(db: Session, email: str, password: str, *, device: str | None, ip: str | None, ua: str | None) -> TokenOut:
    user = db.scalar(select(User).where(User.email == normalise_email(email)))
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        raise Unauthorized("Too many failed attempts. Try again in a few minutes.", code="account_locked")
    if user is None:
        burn_password_check(password)
    if not user or not verify_password(password, user.password_hash):
        if user:
            user.failed_login_count += 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                user.locked_until = now + LOCKOUT
                user.failed_login_count = 0
            audit.record(db, "auth.login_failed", user_id=user.id, ip=ip, entity_type="user", entity_id=user.id)
            db.commit()
        raise Unauthorized("Incorrect email or password", code="invalid_credentials")
    if not user.is_active:
        raise Unauthorized("Account disabled", code="account_disabled")
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    mems = memberships_for(db, user.id)
    default_org = mems[0].org_id if len(mems) == 1 else None
    out = issue_tokens(db, user, default_org, device=device, ip=ip, ua=ua)
    if default_org:
        set_tenant(db, default_org, user_id=user.id)  # membership verified above
    audit.record(db, "auth.login", user_id=user.id, org_id=default_org, ip=ip, entity_type="user", entity_id=user.id)
    return out


def refresh(db: Session, refresh_token: str) -> TokenOut:
    """Rotates the refresh token. Re-use of a revoked token revokes the whole session (theft detection)."""
    s = get_settings()
    sess = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == hash_token(refresh_token)))
    now = utcnow()
    if not sess or sess.revoked_at or sess.expires_at < now:
        raise Unauthorized("Session expired, please log in again", code="session_expired")
    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise Unauthorized("Account disabled")
    token, token_hash = new_refresh_token()
    sess.refresh_token_hash = token_hash
    sess.last_used_at = now
    return TokenOut(
        access_token=create_access_token(user_id=user.id, session_id=sess.id, org_id=None),
        refresh_token=token,
        expires_in=s.access_token_minutes * 60,
    )


def switch_org(db: Session, user: User, session_id: uuid.UUID, org_id: uuid.UUID) -> str:
    set_tenant(db, None, user_id=user.id)
    m = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.org_id == org_id))
    if not m or m.status != "active":
        raise Forbidden("You are not a member of this business", code="not_a_member")
    return create_access_token(user_id=user.id, session_id=session_id, org_id=org_id)


def logout(db: Session, session_id: uuid.UUID) -> None:
    sess = db.get(AuthSession, session_id)
    if sess and not sess.revoked_at:
        sess.revoked_at = utcnow()


def change_password(db: Session, user: User, session_id: uuid.UUID, current: str, new: str, ip: str | None) -> int:
    """Sets a new password after checking the current one. Signs out every other session; returns how many."""
    if not verify_password(current, user.password_hash):
        audit.record(db, "auth.password_change_failed", user_id=user.id, ip=ip, entity_type="user", entity_id=user.id)
        db.commit()
        raise ValidationFailed("The current password is not correct", code="wrong_password")
    if verify_password(new, user.password_hash):
        raise ValidationFailed("Choose a password different from the current one", code="same_password")
    user.password_hash = hash_password(new)
    now = utcnow()
    others = db.scalars(
        select(AuthSession).where(
            AuthSession.user_id == user.id, AuthSession.id != session_id, AuthSession.revoked_at.is_(None)
        )
    ).all()
    for sess in others:
        sess.revoked_at = now
    audit.record(
        db,
        "auth.password_changed",
        user_id=user.id,
        ip=ip,
        entity_type="user",
        entity_id=user.id,
        data={"signed_out": len(others)},
    )
    return len(others)


def update_profile(db: Session, user: User, data: ProfileIn) -> User:
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(user, k, v)
    audit.record(
        db, "auth.profile_updated", user_id=user.id, entity_type="user", entity_id=user.id, data={"fields": sorted(changes)}
    )
    return user
