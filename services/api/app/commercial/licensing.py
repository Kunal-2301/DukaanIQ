"""One-time software licences: issuing, activation and offline verification.

Licensing server (the platform, holds the Ed25519 private key):
  issue licence -> licence key (shown once) -> installation activates (key + installation id) -> signed token.
  Tokens are refreshed periodically; a suspended/revoked licence stops getting new tokens.
Installation (self-hosted, holds only the public key):
  stores the token, verifies the signature offline on every check. States:
    valid         now < refresh_after
    refresh_due   refresh_after <= now < grace_until   (fully working; refresh is attempted, owner is warned)
    grace_expired now >= grace_until                   (restricted: see below)
    expired       licence valid_until has passed       (restricted)
    unlicensed / invalid                               (restricted)
  "Restricted" never stops billing, stock, purchases, customers, reports or data export. It pauses growth (new
  branches/users/devices/products) and premium features until a valid token is installed. A busy shop is never
  locked out by activation trouble.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import secrets
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.commercial.models import AppRelease, InstallationLicence, LicenceActivation, SoftwareLicence
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import Conflict, DomainError, Forbidden, NotFound, ServiceUnavailable, ValidationFailed

ISSUER = "dukaaniq-licensing"
ALG = "EdDSA"
_KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


# ------------------------------------------------------------------------------------------------ keys
def generate_keypair() -> tuple[str, str]:
    """Returns (private_b64, public_b64), raw 32-byte keys."""
    priv = Ed25519PrivateKey.generate()
    raw_priv = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    raw_pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw_priv).decode(), base64.b64encode(raw_pub).decode()


def _private_key() -> Ed25519PrivateKey:
    raw = get_settings().licence_private_key
    if not raw:
        raise ServiceUnavailable("Licence issuing is not configured on this server", code="licensing_not_configured")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))


def _public_key() -> Ed25519PublicKey:
    s = get_settings()
    if s.licence_public_key:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(s.licence_public_key))
    if s.licence_private_key:  # the licensing server verifies its own tokens
        return _private_key().public_key()
    raise ServiceUnavailable("No licence public key configured", code="licensing_not_configured")


def hash_key(key: str) -> str:
    return hashlib.sha256(normalise_key(key).encode()).hexdigest()


def normalise_key(key: str) -> str:
    return "".join(ch for ch in key.upper() if ch.isalnum())


def new_licence_key() -> str:
    body = "".join(secrets.choice(_KEY_ALPHABET) for _ in range(20))  # ~100 bits
    return "DIQ-" + "-".join(body[i : i + 5] for i in range(0, 20, 5))


# ------------------------------------------------------------------------------------------------ tokens
def _token(lic: SoftwareLicence, act: LicenceActivation, now: dt.datetime) -> str:
    refresh_after = now + dt.timedelta(days=lic.refresh_interval_days)
    grace_until = refresh_after + dt.timedelta(days=lic.offline_grace_days)
    payload = {
        "iss": ISSUER,
        "sub": str(lic.id),
        "aud": act.installation_id,
        "iat": int(now.timestamp()),
        "jti": str(uuid.uuid4()),
        "licensee": lic.licensee_name,
        "edition": lic.edition,
        "limits": lic.limits or {},
        "features": lic.features or {},
        "max_installations": lic.max_installations,
        "valid_until": lic.valid_until.isoformat() if lic.valid_until else None,
        "maintenance_until": lic.maintenance_until.isoformat(),
        "refresh_after": int(refresh_after.timestamp()),
        "grace_until": int(grace_until.timestamp()),
        "key_hint": lic.key_hint,
    }
    act.tokens_issued += 1
    act.last_seen_at = now
    return jwt.encode(payload, _private_key(), algorithm=ALG)


def verify_token(token: str, installation_id: str) -> dict[str, Any]:
    """Offline verification: signature, issuer, audience (this installation). Time checks are done by `evaluate`."""
    try:
        return jwt.decode(
            token,
            _public_key(),
            algorithms=[ALG],
            audience=installation_id,
            issuer=ISSUER,
            options={"require": ["iss", "sub", "aud", "iat", "refresh_after", "grace_until"], "verify_exp": False},
        )
    except jwt.PyJWTError as e:
        raise ValidationFailed(
            f"Licence token is not valid for this installation ({type(e).__name__})", code="licence_invalid"
        ) from e


def evaluate(claims: dict[str, Any] | None, now: dt.datetime, *, error: str | None = None) -> dict[str, Any]:
    if claims is None:
        state = "invalid" if error else "unlicensed"
        return {
            "state": state,
            "restricted": True,
            "warnings": [
                "This installation has no valid licence. Billing and daily operations continue; adding branches, users "
                "or devices and premium features are paused until a licence is activated." + (f" ({error})" if error else "")
            ],
        }
    ts = now.timestamp()
    valid_until = dt.date.fromisoformat(claims["valid_until"]) if claims.get("valid_until") else None
    out: dict[str, Any] = {
        "licensee": claims.get("licensee"),
        "edition": claims.get("edition"),
        "limits": claims.get("limits") or {},
        "features": claims.get("features") or {},
        "valid_until": claims.get("valid_until"),
        "maintenance_until": claims.get("maintenance_until"),
        "refresh_after": dt.datetime.fromtimestamp(claims["refresh_after"], dt.UTC).isoformat(),
        "grace_until": dt.datetime.fromtimestamp(claims["grace_until"], dt.UTC).isoformat(),
        "key_hint": claims.get("key_hint"),
        "warnings": [],
    }
    if valid_until and now.date() > valid_until:
        out.update(state="expired", restricted=True)
        out["warnings"].append(
            f"The licence term ended on {valid_until.isoformat()}. Billing continues; premium "
            "features and growth are paused. Renew the licence to restore them."
        )
    elif ts < claims["refresh_after"]:
        out.update(state="valid", restricted=False)
    elif ts < claims["grace_until"]:
        days = max(0, int((claims["grace_until"] - ts) // 86400))
        out.update(state="refresh_due", restricted=False, grace_days_left=days)
        out["warnings"].append(
            f"Licence check-in is due. Connect to the internet within {days} day(s) to refresh it; "
            "everything keeps working until then."
        )
    else:
        out.update(state="grace_expired", restricted=True)
        out["warnings"].append(
            "The licence could not be refreshed within the offline grace period. Billing continues; "
            "premium features and growth are paused until the licence is refreshed."
        )
    return out


def update_entitled(maintenance_until: str | dt.date | None, released_on: dt.date) -> bool:
    if maintenance_until is None:
        return False
    m = dt.date.fromisoformat(maintenance_until) if isinstance(maintenance_until, str) else maintenance_until
    return released_on <= m


# ------------------------------------------------------------------------------------------------ licensing server
def issue_licence(db: Session, actor_id: uuid.UUID | None, data: dict[str, Any]) -> tuple[SoftwareLicence, str]:
    key = new_licence_key()
    lic = SoftwareLicence(
        key_hash=hash_key(key),
        key_hint=normalise_key(key)[-4:],
        licensee_name=data["licensee_name"],
        licensee_email=data.get("licensee_email"),
        org_id=data.get("org_id"),
        edition=data["edition"],
        limits=data.get("limits") or {},
        features=data.get("features") or {},
        max_installations=data.get("max_installations", 1),
        valid_until=data.get("valid_until"),
        maintenance_until=data["maintenance_until"],
        offline_grace_days=data.get("offline_grace_days") or get_settings().licence_offline_grace_days,
        refresh_interval_days=data.get("refresh_interval_days", 30),
        issued_by=actor_id,
        notes=data.get("notes"),
    )
    db.add(lic)
    db.flush()
    audit.record(
        db,
        "licence.issued",
        user_id=actor_id,
        org_id=lic.org_id,
        entity_type="software_licence",
        entity_id=lic.id,
        data={"edition": lic.edition, "max_installations": lic.max_installations},
    )
    return lic, key


def _usable(lic: SoftwareLicence, today: dt.date) -> None:
    if lic.status == "revoked":
        raise Forbidden("This licence has been revoked", code="licence_revoked")
    if lic.status == "suspended":
        raise Forbidden("This licence is suspended. Contact support.", code="licence_suspended")
    if lic.valid_until and today > lic.valid_until:
        raise Forbidden("This licence term has ended", code="licence_expired")


def _activation(
    db: Session,
    lic: SoftwareLicence,
    installation_id: str,
    name: str | None,
    app_version: str | None,
    fingerprint: str | None,
    method: str,
) -> LicenceActivation:
    act = db.scalar(
        select(LicenceActivation)
        .where(LicenceActivation.licence_id == lic.id, LicenceActivation.installation_id == installation_id)
        .with_for_update()
    )
    if act is None or act.status != "active":
        active = (
            db.scalar(
                select(func.count())
                .select_from(LicenceActivation)
                .where(LicenceActivation.licence_id == lic.id, LicenceActivation.status == "active")
            )
            or 0
        )
        if active >= lic.max_installations:
            raise Conflict(
                f"This licence is already active on {active} installation(s), the maximum. Deactivate one first.",
                code="installation_limit",
            )
    if act is None:
        act = LicenceActivation(licence_id=lic.id, installation_id=installation_id, method=method)
        db.add(act)
    act.status, act.deactivated_at = "active", None
    act.installation_name = name or act.installation_name
    act.app_version = app_version or act.app_version
    if fingerprint:
        act.fingerprint_hash = hashlib.sha256(fingerprint.encode()).hexdigest()
    return act


def activate(
    db: Session, key: str, installation_id: str, name: str | None, app_version: str | None, fingerprint: str | None = None
) -> str:
    lic = db.scalar(select(SoftwareLicence).where(SoftwareLicence.key_hash == hash_key(key)).with_for_update())
    if lic is None:
        raise NotFound("Licence key not recognised", code="licence_not_found")
    now = utcnow()
    _usable(lic, now.date())
    act = _activation(db, lic, installation_id, name, app_version, fingerprint, "online")
    db.flush()
    token = _token(lic, act, now)
    audit.record(
        db,
        "licence.activated",
        org_id=lic.org_id,
        actor_kind="system",
        entity_type="licence_activation",
        entity_id=act.id,
        data={"installation": installation_id[:64], "name": name},
    )
    return token


def offline_token(db: Session, actor_id: uuid.UUID, licence_id: uuid.UUID, installation_id: str, name: str | None) -> str:
    """For installations that never go online: the admin issues the token, the owner installs it by hand."""
    lic = db.get(SoftwareLicence, licence_id, with_for_update=True)
    if lic is None:
        raise NotFound("Licence not found")
    now = utcnow()
    _usable(lic, now.date())
    act = _activation(db, lic, installation_id, name, None, None, "offline")
    db.flush()
    token = _token(lic, act, now)
    audit.record(
        db,
        "licence.offline_token",
        user_id=actor_id,
        org_id=lic.org_id,
        entity_type="licence_activation",
        entity_id=act.id,
        data={"installation": installation_id[:64]},
    )
    return token


def _from_token(db: Session, token: str) -> tuple[SoftwareLicence, LicenceActivation]:
    try:
        aud = jwt.decode(token, options={"verify_signature": False})["aud"]
    except (jwt.PyJWTError, KeyError) as e:
        raise ValidationFailed("Malformed licence token", code="licence_invalid") from e
    claims = verify_token(token, str(aud))  # our signature: any age is acceptable for refresh
    lic = db.get(SoftwareLicence, uuid.UUID(claims["sub"]), with_for_update=True)
    act = db.scalar(
        select(LicenceActivation).where(
            LicenceActivation.licence_id == uuid.UUID(claims["sub"]), LicenceActivation.installation_id == claims["aud"]
        )
    )
    if lic is None or act is None:
        raise NotFound("Activation not found", code="activation_not_found")
    return lic, act


def refresh(db: Session, token: str, app_version: str | None = None) -> str:
    lic, act = _from_token(db, token)
    if act.status != "active":
        raise Forbidden("This installation was deactivated", code="activation_inactive")
    now = utcnow()
    _usable(lic, now.date())
    act.app_version = app_version or act.app_version
    return _token(lic, act, now)


def deactivate(db: Session, token: str) -> None:
    lic, act = _from_token(db, token)
    act.status, act.deactivated_at = "deactivated", utcnow()
    audit.record(
        db, "licence.deactivated", org_id=lic.org_id, actor_kind="system", entity_type="licence_activation", entity_id=act.id
    )


def latest_release(db: Session, channel: str, token: str | None) -> dict[str, Any]:
    rel = db.scalar(
        select(AppRelease)
        .where(AppRelease.channel == channel, AppRelease.is_active.is_(True))
        .order_by(AppRelease.released_on.desc(), AppRelease.created_at.desc())
        .limit(1)
    )
    if rel is None:
        return {"release": None}
    out: dict[str, Any] = {
        "release": {
            "version": rel.version,
            "released_on": rel.released_on.isoformat(),
            "notes": rel.notes,
            "schema_rev": rel.schema_rev,
            "download_url": rel.download_url,
        }
    }
    if token:
        lic, _ = _from_token(db, token)
        out["entitled"] = update_entitled(lic.maintenance_until, rel.released_on)
        out["maintenance_until"] = lic.maintenance_until.isoformat()
    return out


# ------------------------------------------------------------------------------------------------ installation side
def local_row(db: Session) -> InstallationLicence:
    row = db.get(InstallationLicence, 1)
    if row is None:
        row = InstallationLicence(id=1, installation_id=str(uuid.uuid4()))
        db.add(row)
        db.flush()
    return row


def local_status(db: Session, now: dt.datetime | None = None) -> dict[str, Any]:
    row = local_row(db)
    now = now or utcnow()
    claims, error = None, None
    if row.token:
        try:
            claims = verify_token(row.token, row.installation_id)
        except DomainError as e:
            error = e.message
    out = evaluate(claims, now, error=error)
    out.update(
        installation_id=row.installation_id,
        installed_at=row.installed_at.isoformat() if row.installed_at else None,
        last_refresh_at=row.last_refresh_at.isoformat() if row.last_refresh_at else None,
        last_refresh_error=row.last_refresh_error,
    )
    return out


def install_token(
    db: Session, token: str, *, actor_id: uuid.UUID | None = None, org_id: uuid.UUID | None = None
) -> dict[str, Any]:
    row = local_row(db)
    claims = verify_token(token.strip(), row.installation_id)
    row.token, row.installed_at, row.last_refresh_at, row.last_refresh_error = token.strip(), utcnow(), utcnow(), None
    audit.record(
        db,
        "licence.installed",
        user_id=actor_id,
        org_id=org_id,
        entity_type="installation_licence",
        entity_id=row.installation_id,
        data={"edition": claims.get("edition"), "key_hint": claims.get("key_hint")},
    )
    return local_status(db)


def _server(path: str, body: dict, client: Any) -> dict:
    import httpx

    base = get_settings().licensing_server_url.rstrip("/")
    if not base:
        raise ServiceUnavailable(
            "LICENSING_SERVER_URL is not configured; install a licence token by hand instead", code="licensing_server_unset"
        )
    try:
        r = client.post(f"{base}/api/v1/licensing{path}", json=body, timeout=20.0)
    except httpx.HTTPError as e:
        raise ServiceUnavailable(f"Licensing server unreachable ({type(e).__name__})", code="licensing_unreachable") from e
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400:
        err = data.get("error", {})
        raise DomainError(
            err.get("message", f"Licensing server returned {r.status_code}"), code=err.get("code", "licensing_error")
        )
    return data


def activate_online(
    db: Session,
    key: str,
    name: str | None,
    client: Any,
    *,
    actor_id: uuid.UUID | None = None,
    org_id: uuid.UUID | None = None,
    app_version: str | None = None,
) -> dict[str, Any]:
    row = local_row(db)
    data = _server(
        "/activate",
        {"licence_key": key, "installation_id": row.installation_id, "installation_name": name, "app_version": app_version},
        client,
    )
    return install_token(db, data["token"], actor_id=actor_id, org_id=org_id)


def refresh_online(db: Session, client: Any, app_version: str | None = None) -> dict[str, Any]:
    row = local_row(db)
    if not row.token:
        raise ValidationFailed("No licence installed yet", code="licence_missing")
    try:
        data = _server("/refresh", {"token": row.token, "app_version": app_version}, client)
    except DomainError as e:
        row.last_refresh_error = f"{e.code}: {e.message}"[:500]
        raise
    verify_token(data["token"], row.installation_id)
    row.token, row.last_refresh_at, row.last_refresh_error = data["token"], utcnow(), None
    return local_status(db)


def refresh_if_due(db: Session, client: Any) -> dict[str, Any]:
    st = local_status(db)
    if st["state"] in ("refresh_due", "grace_expired") or (
        st["state"] == "valid"
        and st.get("refresh_after")
        and dt.datetime.fromisoformat(st["refresh_after"]) - utcnow() < dt.timedelta(days=3)
    ):
        try:
            return refresh_online(db, client)
        except DomainError:
            return local_status(db)
    return st


def main() -> None:  # pragma: no cover - CLI
    import sys

    if sys.argv[1:] == ["keygen"]:
        priv, pub = generate_keypair()
        print(f"LICENCE_PRIVATE_KEY={priv}   # licensing server only\nLICENCE_PUBLIC_KEY={pub}")
    else:
        raise SystemExit("usage: python -m app.commercial.licensing keygen")


if __name__ == "__main__":  # pragma: no cover
    main()
