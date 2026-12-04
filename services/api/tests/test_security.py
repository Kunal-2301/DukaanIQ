"""Security tests: token forgery, account enumeration, a cross-tenant sweep of every API route that takes an id,
injection through search/sort/headers, upload and request-size validation, and response headers.

The sweep is generated from the OpenAPI schema, so new routes are covered without editing this file. Business A is
populated with real data; business B (an owner, so permissions never mask tenancy checks) then calls every route
with A's ids in the path and in every *_id body field. Afterwards A's data must be unchanged, no response to B may
contain anything of A's, and no row in the database may reference another business's row.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import uuid
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import Api, make_business, uniq
from tests.helpers import grn, product, sell, supplier

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MARKER = "ZQXSECRET"  # appears only in business A's data
# Not called by the sweep: authentication/session flows, node-authenticated sync endpoints, the public licensing
# endpoints, and long-running jobs (forecasts are covered by their own tests).
SKIP = ("/api/v1/auth/", "/api/v1/sync/push", "/api/v1/sync/pull", "/api/v1/sync/heartbeat", "/api/v1/sync/snapshot")
SKIP += ("/api/v1/licensing/", "/api/v1/intelligence/forecasts", "/api/v1/intelligence/run")
A_LISTS = [  # A's data, compared before and after the sweep
    "/products?limit=100",
    "/suppliers",
    "/customers",
    "/sales",
    "/expenses",
    "/stores",
    "/members",
    "/roles",
    "/categories",
    "/procurement/orders",
    "/documents",
    "/support/requests",
    "/copilot/conversations",
    "/events",
]


def _get(api: Api, path: str) -> Any:
    r = api.c.get(f"/api/v1{path}", headers=api.headers())
    return r.json() if r.status_code == 200 else None


def _ids(obj: Any) -> set[str]:
    return set(UUID_RE.findall(json.dumps(obj, default=str)))


def _openapi(client) -> dict:  # type: ignore[no-untyped-def]
    return client.get("/api/v1/openapi.json").json()


def _parameterless_gets(spec: dict) -> list[str]:
    return [
        p.removeprefix("/api/v1")
        for p, ops in spec["paths"].items()
        if "get" in ops
        and "{" not in p
        and p.startswith("/api/v1")
        and not p.startswith(SKIP)
        and not p.startswith("/api/v1/admin")
    ]


def _example(schema: dict, spec: dict, ids: list[str], depth: int = 0) -> Any:
    """Smallest plausible value for a JSON schema; uuid fields get one of business A's ids."""
    comps = spec["components"]["schemas"]
    if "$ref" in schema:
        return _example(comps[schema["$ref"].rsplit("/", 1)[-1]], spec, ids, depth)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"] or schema[key]
            return _example(options[0], spec, ids, depth)
    if "allOf" in schema:
        return _example(schema["allOf"][0], spec, ids, depth)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        if depth > 4:
            return {}
        props = schema.get("properties", {})
        wanted = set(schema.get("required", [])) | {k for k in props if k.endswith("_id")}
        return {k: _example(props[k], spec, ids, depth + 1) for k in wanted if k in props}
    if t == "array":
        return [_example(schema.get("items", {}), spec, ids, depth + 1)] if depth <= 4 else []
    if t == "integer":
        return 1
    if t == "number":
        return 1
    if t == "boolean":
        return False
    fmt = schema.get("format")
    if fmt == "uuid":
        return ids[depth % len(ids)]
    if fmt == "date":
        return dt.date.today().isoformat()
    if fmt == "date-time":
        return dt.datetime.now(dt.UTC).isoformat()
    if fmt == "email":
        return "probe@example.com"
    if "pattern" in schema:  # decimals are strings with a pattern
        return "1"
    return "probe"


def _body_for(op: dict, spec: dict, ids: list[str]) -> dict | None:
    content = op.get("requestBody", {}).get("content", {})
    if "application/json" not in content:
        return None
    return _example(content["application/json"]["schema"], spec, ids)


@pytest.fixture(scope="module")
def tenants(client):  # type: ignore[no-untyped-def]
    """Business A with data in most modules; business B, an unrelated owner."""
    a = make_business(client, "retail", gst_status="unregistered")
    soap = product(a, f"{MARKER} Soap", "40")
    oil = product(a, f"{MARKER} Oil", "180")
    sup = supplier(a, f"{MARKER} Traders")
    grn(a, sup["id"], [{"product_id": soap["id"], "qty": "20", "unit_cost": "25"}])
    cust = a.post("/customers", {"name": f"{MARKER} Customer", "phone": "9811111111"}, expected=201)
    sell(a, [{"product_id": soap["id"], "qty": "2"}], [{"method": "credit", "amount": "80"}], customer_id=cust["id"])
    a.post("/categories", {"name": f"{MARKER} Category"}, expected=201)
    a.post(
        "/procurement/orders",
        {"supplier_id": sup["id"], "items": [{"product_id": oil["id"], "qty": "5", "unit_price": "150"}]},
        expected=201,
    )
    cat = a.get("/expenses/categories")[0]
    a.post(
        "/expenses",
        {"category_id": cat["id"], "amount": "500", "expense_date": dt.date.today().isoformat(), "notes": MARKER},
        expected=201,
    )
    a.post("/support/requests", {"subject": f"{MARKER} help", "body": "printer"}, expected=201)
    a.post("/copilot/chat", {"message": "What were my sales today?"})
    a.post(
        "/events",
        {
            "name": f"{MARKER} fair",
            "event_type": "local_event",
            "start_date": dt.date.today().isoformat(),
            "end_date": dt.date.today().isoformat(),
        },
        expected=201,
    )
    csv = f"product,qty,rate\n{MARKER} Oil,5,150\n".encode()
    r = client.post(
        "/api/v1/documents",
        files={"file": ("quote.csv", csv, "text/csv")},
        data={"doc_type": "quotation"},
        headers=a.headers(),
    )
    assert r.status_code == 201, r.text
    b = make_business(client, "kirana")
    return a, b


# ------------------------------------------------------------------------------------------------ tokens
def _claims(api: Api) -> dict:
    return jwt.decode(api.token, options={"verify_signature": False})


def _status(client, token: str) -> tuple[int, str]:  # type: ignore[no-untyped-def]
    r = client.get("/api/v1/orgs/current", headers={"Authorization": f"Bearer {token}"})
    return r.status_code, r.json().get("error", {}).get("code", "")


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")  # the forged token's weak key is the point
def test_forged_and_stale_tokens_are_rejected(client, settings, tenants):  # type: ignore[no-untyped-def]
    a, b = tenants
    claims = _claims(a)
    assert _status(client, a.token)[0] == 200
    # payload edited to point at another business, original signature kept
    head, _, sig = a.token.split(".")
    edited = jwt.utils.base64url_encode(json.dumps({**claims, "org": b.org_id}).encode()).decode()
    assert _status(client, f"{head}.{edited}.{sig}")[0] == 401
    # unsigned ("alg": "none") and signed with a guessed secret
    assert _status(client, jwt.encode({**claims, "org": b.org_id}, None, algorithm="none"))[0] == 401
    assert _status(client, jwt.encode(claims, "change-me", algorithm="HS256"))[0] == 401
    # correctly signed but expired / wrong type / unknown session (a leaked secret alone is not enough)
    expired = {**claims, "exp": int(dt.datetime.now(dt.UTC).timestamp()) - 5}
    assert _status(client, jwt.encode(expired, settings.jwt_secret, algorithm="HS256")) == (401, "token_expired")
    assert _status(client, jwt.encode({**claims, "typ": "refresh"}, settings.jwt_secret, algorithm="HS256"))[0] == 401
    ghost = {**claims, "sid": str(uuid.uuid4())}
    assert _status(client, jwt.encode(ghost, settings.jwt_secret, algorithm="HS256")) == (401, "session_revoked")
    # malformed headers
    for bad in ("Bearer", "Bearer ", "Basic abc", "Bearer a.b", "bearer " + "x" * 5000):
        r = client.get("/api/v1/orgs/current", headers={"Authorization": bad})
        assert r.status_code == 401


def test_logout_revokes_the_access_token(client):  # type: ignore[no-untyped-def]
    api = make_business(client, "kirana")
    assert _status(client, api.token)[0] == 200
    client.post("/api/v1/auth/logout", headers=api.headers())
    assert _status(client, api.token) == (401, "session_revoked")


def test_login_does_not_reveal_which_emails_exist(client, tenants, monkeypatch):  # type: ignore[no-untyped-def]
    from app.identity import service

    a, _ = tenants
    burned: list[str] = []
    real = service.burn_password_check
    monkeypatch.setattr(service, "burn_password_check", lambda pw: (burned.append(pw), real(pw)))

    def attempt(email: str) -> dict:
        r = client.post("/api/v1/auth/login", json={"email": email, "password": "Wrong-passw0rd"})
        assert r.status_code == 401
        return r.json()["error"]

    unknown, known = attempt(f"{uniq('nobody')}@example.com"), attempt(a.email)
    assert unknown == known  # same code and message
    assert len(burned) == 1  # the unknown account still paid for one Argon2 check (no timing difference)


def test_spoofed_tenant_headers(client, tenants):  # type: ignore[no-untyped-def]
    a, b = tenants
    for org in (a.org_id, "' OR 1=1 --", "00000000-0000-0000-0000-000000000000"):
        r = client.get("/api/v1/products", headers={"Authorization": f"Bearer {b.token}", "X-Org-Id": org})
        assert r.status_code in (403, 422), (org, r.status_code)
        assert MARKER not in r.text
    for store in (a.store_id, "../../etc/passwd", "1; DROP TABLE stores"):
        r = client.get("/api/v1/products", headers={**b.headers(), "X-Store-Id": store})
        assert MARKER not in r.text and r.status_code != 500


# ------------------------------------------------------------------------------------------------ the sweep
def _tenant_row_counts(admin_engine, org_id: str) -> dict[str, int]:  # type: ignore[no-untyped-def]
    with admin_engine.connect() as c:
        tables = c.execute(
            text(
                "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND column_name = 'org_id' ORDER BY table_name"
            )
        ).scalars()
        return {
            t: c.execute(text(f'SELECT count(*) FROM "{t}" WHERE org_id = :o'), {"o": org_id}).scalar() or 0
            for t in list(tables)
        }


def _cross_tenant_references(admin_engine) -> list[str]:  # type: ignore[no-untyped-def]
    """Every foreign key between two tenant tables: rows whose org differs from the referenced row's org."""
    with admin_engine.connect() as c:
        fks = c.execute(
            text(
                """
                SELECT tc.table_name, kcu.column_name, ccu.table_name, ccu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
                JOIN information_schema.constraint_column_usage ccu
                  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
                  AND kcu.column_name <> 'org_id'
                  AND EXISTS (SELECT 1 FROM information_schema.columns x WHERE x.table_name = tc.table_name
                              AND x.table_schema = 'public' AND x.column_name = 'org_id')
                  AND EXISTS (SELECT 1 FROM information_schema.columns y WHERE y.table_name = ccu.table_name
                              AND y.table_schema = 'public' AND y.column_name = 'org_id')
                """
            )
        ).all()
        bad = []
        for child, col, parent, pcol in fks:
            n = c.execute(
                text(
                    f'SELECT count(*) FROM "{child}" ch JOIN "{parent}" pa ON ch."{col}" = pa."{pcol}" '
                    "WHERE ch.org_id <> pa.org_id"
                )
            ).scalar()
            if n:
                bad.append(f"{child}.{col} -> {parent}.{pcol}: {n} row(s)")
        return bad


def test_cross_tenant_sweep_of_every_route(client, tenants, admin_engine):  # type: ignore[no-untyped-def]
    a, b = tenants
    spec = _openapi(client)
    lists = _parameterless_gets(spec)
    seen_by_a = set().union(*(_ids(_get(a, p)) for p in lists))
    seen_by_b = set().union(*(_ids(_get(b, p)) for p in lists))
    a_only = sorted(seen_by_a - seen_by_b - {b.org_id, b.store_id})  # shared catalogue ids are visible to both
    assert a.org_id in a_only and len(a_only) > 25, len(a_only)
    probe_ids = a_only[:60]
    before_rows = _tenant_row_counts(admin_engine, a.org_id)
    before_data = {p: _get(a, p) for p in A_LISTS}

    leaks, server_errors, accepted = [], [], []
    calls = 0
    sweeper = TestClient(client.app, raise_server_exceptions=False)  # collect 500s instead of stopping at the first
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/v1") or path.startswith(SKIP):
            continue
        params = re.findall(r"{(\w+)}", path)
        for method, op in ops.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            if not params and method == "get":
                continue  # list endpoints: covered by the leak check below
            targets = probe_ids if params else probe_ids[:3]
            for i, target in enumerate(targets):
                url = path
                for p in params:
                    url = url.replace("{" + p + "}", target if p.endswith("id") else "probe")  # kind/action/table
                ids = [target, *probe_ids[i + 1 : i + 4]]
                body = _body_for(op, spec, ids) if method != "get" else None
                r = sweeper.request(method.upper(), url, json=body, headers=b.headers())
                calls += 1
                sent = set(ids) | {target}
                if r.status_code >= 500:
                    server_errors.append(f"{method.upper()} {url} -> {r.status_code}")
                if MARKER in r.text or (_ids_in(r.text) & set(a_only)) - sent:
                    leaks.append(f"{method.upper()} {url} -> {r.status_code}: {r.text[:200]}")
                if params and 200 <= r.status_code < 300 and method != "get":
                    accepted.append(f"{method.upper()} {url} -> {r.status_code}")
    # B's own list endpoints never show A's data either
    for p in lists:
        r = client.get(f"/api/v1{p}", headers=b.headers())
        if MARKER in r.text or _ids_in(r.text) & set(a_only):
            leaks.append(f"GET {p}: {r.text[:200]}")

    assert calls > 1000, calls
    assert not leaks, "\n".join(leaks[:20])
    assert not server_errors, "\n".join(server_errors[:20])
    assert not accepted, "a write with another business's id in the path succeeded:\n" + "\n".join(accepted[:20])
    assert _tenant_row_counts(admin_engine, a.org_id) == before_rows
    assert {p: _get(a, p) for p in A_LISTS} == before_data
    assert _cross_tenant_references(admin_engine) == []


def _ids_in(body: str) -> set[str]:
    return set(UUID_RE.findall(body))


# ------------------------------------------------------------------------------------------------ injection
@pytest.mark.parametrize(
    "q",
    ["' OR '1'='1", "%", "_", "\\", "'; DROP TABLE products; --", "%' UNION SELECT password_hash FROM users --", "\x00"],
)
def test_search_input_is_data_not_sql(client, tenants, q):  # type: ignore[no-untyped-def]
    _, b = tenants
    r = client.get("/api/v1/products", params={"q": q}, headers=b.headers())
    assert r.status_code in (200, 422), r.text
    assert MARKER not in r.text and "argon2" not in r.text
    if q in ("%", "_"):  # wildcards are literal: A's products never appear for B
        assert all(MARKER not in p["name"] for p in r.json()["items"])


@pytest.mark.parametrize("sort", ["name; DROP TABLE products", "password_hash", "-(SELECT 1)", "org_id", "name,1"])
def test_sort_parameter_is_whitelisted(client, tenants, sort):  # type: ignore[no-untyped-def]
    _, b = tenants
    r = client.get("/api/v1/products", params={"sort": sort}, headers=b.headers())
    assert r.status_code in (200, 422) and "syntax error" not in r.text.lower()


# ------------------------------------------------------------------------------------------------ uploads / size
def _upload(client, api: Api, name: str, data: bytes, ctype: str = "application/octet-stream"):  # type: ignore[no-untyped-def]
    return client.post(
        "/api/v1/documents",
        files={"file": (name, io.BytesIO(data), ctype)},
        data={"doc_type": "purchase_invoice"},
        headers=api.headers(),
    )


def test_upload_validation(client, tenants):  # type: ignore[no-untyped-def]
    _, b = tenants
    exe = b"MZ\x90\x00" + b"\x00" * 200
    r = _upload(client, b, "invoice.pdf", exe, "application/pdf")
    assert r.status_code == 422 and r.json()["error"]["code"] == "content_mismatch"
    html = b"<html><script>alert(document.cookie)</script></html>"
    assert _upload(client, b, "invoice.png", html, "image/png").json()["error"]["code"] == "content_mismatch"
    assert _upload(client, b, "page.html", html, "text/html").json()["error"]["code"] == "unsupported_type"
    assert _upload(client, b, "logo.svg", b"<svg onload=alert(1)/>", "image/svg+xml").status_code == 422
    assert _upload(client, b, "empty.csv", b"", "text/csv").json()["error"]["code"] == "empty_file"
    # path traversal in the name is neutralised and the file is served back as an inert download
    r = _upload(client, b, "../../../etc/passwd.csv", b"product,qty\nsalt,1\n", "text/csv")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert "/" not in doc["filename"] and ".." not in doc["filename"]
    f = client.get(f"/api/v1/documents/{doc['id']}/file", headers=b.headers())
    assert f.status_code == 200 and f.headers["x-content-type-options"] == "nosniff"
    assert f.headers["content-disposition"].startswith("attachment")


def test_request_size_limits(client, tenants, settings):  # type: ignore[no-untyped-def]
    _, b = tenants
    too_big_json = {"name": "x" * (settings.max_request_mb * 1024 * 1024 + 10), "selling_price": "1"}
    assert client.post("/api/v1/products", json=too_big_json, headers=b.headers()).status_code == 413
    over_file_limit = b"a,b\n" + b"1,2\n" * ((settings.max_upload_mb * 1024 * 1024) // 4 + 1000)
    r = _upload(client, b, "big.csv", over_file_limit, "text/csv")
    assert r.status_code in (413, 422) and r.json().get("error", {}).get("code", "file_too_large") == "file_too_large"
    way_over = b"0" * ((settings.max_upload_mb + 3) * 1024 * 1024)
    assert _upload(client, b, "huge.csv", way_over, "text/csv").status_code == 413


def test_security_headers_on_api_responses(client):  # type: ignore[no-untyped-def]
    for path in ("/health/live", "/api/v1/products"):
        r = client.get(path)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "server" not in {k.lower() for k in r.headers} or "uvicorn" not in r.headers.get("server", "")


@pytest.mark.parametrize("secret", ["change-me-in-every-environment", "short-secret", ""])
def test_production_refuses_weak_jwt_secrets(monkeypatch, secret):  # type: ignore[no-untyped-def]
    from app.core import config

    monkeypatch.setattr(config, "export_credentials", lambda *a, **k: [])  # never pull real keys into tests
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", secret)
    config.get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            config.get_settings()
        monkeypatch.setenv("JWT_SECRET", "x" * 32)
        config.get_settings.cache_clear()
        assert config.get_settings().is_production
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()
        config.get_settings()


# ------------------------------------------------------------------------------------------------ same-business refs
def test_every_tenant_foreign_key_has_a_same_business_check(admin_engine):  # type: ignore[no-untyped-def]
    """Like test_rls_coverage: a new foreign key between tenant tables needs install_same_org_checks() in its
    migration, or a client-supplied id could point at another business's row (RLS does not cover FK checks)."""
    from migrations.rls import TENANT_FKS_SQL

    with admin_engine.connect() as c:
        fks = c.exec_driver_sql(TENANT_FKS_SQL).all()
        triggers = {
            (r[0], arg)
            for r in c.execute(
                text(
                    "SELECT c.relname, unnest(string_to_array(encode(t.tgargs, 'escape'), E'\\\\000')) "
                    "FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE t.tgname LIKE '%\\_same\\_org'"
                )
            )
            for arg in [r[1]]
        }
    assert len(fks) > 100
    missing = [f"{child}.{col}" for child, col, _, _ in fks if (child, col) not in triggers]
    assert missing == [], f"foreign keys without a same-business check: {missing}"


def test_ids_of_another_business_cannot_be_attached(client, tenants, admin_engine):  # type: ignore[no-untyped-def]
    """Found by probing: promotions/categories/events copied a client-sent store_id/parent_id without a lookup. The
    database now refuses any such reference, on every table, whichever code path writes it."""
    a, b = tenants
    a_category = a.get("/categories")[0]["id"]
    today = dt.date.today().isoformat()
    attempts = [
        ("/promotions", {"name": "x", "kind": "percent_off", "rules": {"percent": 10}, "store_id": a.store_id}),
        ("/categories", {"name": "x", "parent_id": a_category}),
        (
            "/events",
            {"name": "x", "event_type": "local_event", "start_date": today, "end_date": today, "store_id": a.store_id},
        ),
    ]
    for path, body in attempts:
        r = client.post(f"/api/v1{path}", json=body, headers=b.headers())
        assert r.status_code in (404, 422), (path, r.status_code, r.text)
        assert MARKER not in r.text
    assert _cross_tenant_references(admin_engine) == []
    # the same insert straight into the database as the admin role (RLS does not apply to it) is refused too
    import sqlalchemy as sa

    with admin_engine.connect() as c, pytest.raises(sa.exc.IntegrityError, match="cross-business reference"):
        c.execute(
            text(
                "INSERT INTO product_categories (id, org_id, name, sort_order, is_active, parent_id) "
                "VALUES (gen_random_uuid(), :b, 'direct', 0, true, :parent)"
            ),
            {"b": b.org_id, "parent": a_category},
        )
