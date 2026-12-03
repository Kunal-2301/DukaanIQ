"""Migration helpers for tenant isolation (row-level security) and append-only ledgers.

Every table carrying `org_id` must call `enable_tenant_rls`. `tests/test_tenancy.py::test_rls_coverage` enforces it.
"""

from alembic import op

CUR_ORG = "NULLIF(current_setting('app.current_org_id', true), '')::uuid"
CUR_USER = "NULLIF(current_setting('app.current_user_id', true), '')::uuid"
BYPASS = "coalesce(current_setting('app.rls_bypass', true), '') = 'on'"


def enable_tenant_rls(table: str, *, nullable_org: bool = False, extra_using: str | None = None) -> None:
    using = f"org_id = {CUR_ORG} OR {BYPASS}"
    if extra_using:
        using += f" OR ({extra_using})"
    check = f"org_id = {CUR_ORG} OR {BYPASS}"
    if nullable_org:
        check = f"org_id IS NULL OR {check}"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({using}) WITH CHECK ({check})")


def enable_org_table_rls() -> None:
    """organisations: visible to members (via memberships of the current user), the current org, or bypass."""
    op.execute("ALTER TABLE organisations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organisations FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON organisations")
    op.execute(
        f"CREATE POLICY tenant_isolation ON organisations USING (id = {CUR_ORG} OR {BYPASS} OR "
        f"id IN (SELECT m.org_id FROM memberships m WHERE m.user_id = {CUR_USER})) "
        f"WITH CHECK (id = {CUR_ORG} OR {BYPASS})"
    )


def install_append_only_function() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'Table % is append-only; record a reversal/adjustment instead', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def make_append_only(table: str) -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
    op.execute(
        f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
    )
