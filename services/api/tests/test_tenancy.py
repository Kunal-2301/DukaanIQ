"""Tenant isolation: API-level (membership validation) and database-level (RLS) checks."""

import uuid

from sqlalchemy import create_engine, text

from tests.conftest import make_business


def test_cross_tenant_header_spoofing_is_rejected(client):
    a = make_business(client, "kirana")
    b = make_business(client, "retail")
    # A's token with B's org id -> forbidden
    r = client.get("/api/v1/orgs/current", headers={"Authorization": f"Bearer {a.token}", "X-Org-Id": b.org_id})
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_a_member"
    # A's token with B's store id -> not found (store lookup is org-scoped)
    r = client.get("/api/v1/stores", headers={**a.headers(), "X-Store-Id": b.store_id})
    assert r.status_code == 200 and all(s["id"] != b.store_id for s in r.json())
    # Updating B's store through A's org context is impossible
    r = client.patch(f"/api/v1/stores/{b.store_id}", json={"name": "pwned"}, headers=a.headers())
    assert r.status_code == 404


def test_rls_blocks_cross_tenant_reads_at_database_level(client, settings):
    a = make_business(client, "kirana")
    b = make_business(client, "qsr")
    eng = create_engine(settings.database_url)  # non-superuser app role
    with eng.begin() as c:
        c.execute(text("SELECT set_config('app.current_org_id', :o, true)"), {"o": a.org_id})
        stores = c.execute(text("SELECT org_id::text FROM stores")).scalars().all()
        assert stores and set(stores) == {a.org_id}
        orgs = c.execute(text("SELECT id::text FROM organisations")).scalars().all()
        assert orgs == [a.org_id]
        # writing a row for another tenant violates the WITH CHECK clause
        try:
            c.execute(
                text(
                    "INSERT INTO stores (id, org_id, name, code, kind, bill_prefix, is_active, created_at, "
                    "updated_at) VALUES (:i, :o, 'x', 'X1', 'outlet', 'B', true, now(), now())"
                ),
                {"i": str(uuid.uuid4()), "o": b.org_id},
            )
            raise AssertionError("RLS should have rejected the insert")
        except Exception as e:
            assert "row-level security" in str(e)
    with eng.begin() as c:
        # no tenant context -> nothing visible
        assert c.execute(text("SELECT count(*) FROM stores")).scalar() == 0
    eng.dispose()


def test_rls_coverage(admin_engine):
    """Every table with an org_id column must have RLS enabled and forced."""
    with admin_engine.connect() as c:
        rows = c.execute(
            text("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
              AND (EXISTS (SELECT 1 FROM information_schema.columns col
                           WHERE col.table_name = c.relname AND col.column_name = 'org_id')
                   OR c.relname = 'organisations')
        """)
        ).all()
    missing = [r[0] for r in rows if not (r[1] and r[2])]
    assert not missing, f"Tables without RLS: {missing}"
    assert len(rows) > 5


def test_app_role_is_not_superuser(settings):
    eng = create_engine(settings.database_url)
    with eng.connect() as c:
        row = c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
    eng.dispose()
    assert row == (False, False)


def test_audit_log_is_append_only(client, admin_engine):
    make_business(client, "kirana")
    with admin_engine.connect() as c:
        try:
            c.execute(text("UPDATE audit_logs SET action='tampered'"))
            raise AssertionError("audit log update should fail")
        except Exception as e:
            assert "append-only" in str(e)
