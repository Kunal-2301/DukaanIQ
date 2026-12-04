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


# ---------------------------------------------------------------------------------------- same-business references
# RLS hides other businesses' rows, but PostgreSQL checks foreign keys without RLS: an id sent by a client
# (store_id, product_id, parent_id...) could point at another business's row unless every service looks it up first.
# These triggers make the database refuse such a reference, whatever code path wrote it. The lookup runs with the
# RLS bypass set for the duration of the function only (any role, nothing is returned to the caller). A referenced
# row with org_id NULL is a shared platform row (catalogue, rates) and may be referenced by any business.
SAME_ORG_FUNCTION = """
CREATE OR REPLACE FUNCTION enforce_same_org() RETURNS trigger
LANGUAGE plpgsql
SET app.rls_bypass = 'on'
AS $$
DECLARE
  i int;
  ref text;
  parent_org uuid;
  found_row boolean;
BEGIN
  FOR i IN 0 .. (TG_NARGS / 3) - 1 LOOP
    EXECUTE format('SELECT ($1).%I::text', TG_ARGV[i * 3]) INTO ref USING NEW;
    CONTINUE WHEN ref IS NULL;
    EXECUTE format('SELECT org_id, true FROM %I WHERE %I::text = $1', TG_ARGV[i * 3 + 1], TG_ARGV[i * 3 + 2])
      INTO parent_org, found_row USING ref;
    IF found_row AND parent_org IS NOT NULL AND parent_org IS DISTINCT FROM NEW.org_id THEN
      RAISE EXCEPTION 'cross-business reference: %.% points at a row of another business',
        TG_TABLE_NAME, TG_ARGV[i * 3]
        USING ERRCODE = 'foreign_key_violation';
    END IF;
  END LOOP;
  RETURN NULL;
END;
$$;
"""

TENANT_FKS_SQL = """
SELECT ch.relname AS child, a.attname AS col, pa.relname AS parent, pk.attname AS pcol
FROM pg_constraint con
JOIN pg_class ch ON ch.oid = con.conrelid
JOIN pg_class pa ON pa.oid = con.confrelid
JOIN pg_namespace n ON n.oid = ch.relnamespace AND n.nspname = 'public'
JOIN pg_attribute a ON a.attrelid = ch.oid AND a.attnum = con.conkey[1]
JOIN pg_attribute pk ON pk.attrelid = pa.oid AND pk.attnum = con.confkey[1]
WHERE con.contype = 'f' AND array_length(con.conkey, 1) = 1 AND a.attname <> 'org_id'
  AND EXISTS (SELECT 1 FROM pg_attribute x WHERE x.attrelid = ch.oid AND x.attname = 'org_id' AND NOT x.attisdropped)
  AND EXISTS (SELECT 1 FROM pg_attribute y WHERE y.attrelid = pa.oid AND y.attname = 'org_id' AND NOT y.attisdropped)
ORDER BY 1, 2
"""


def install_same_org_checks() -> None:
    """(Re)create the same-business trigger on every table with a foreign key to another tenant table. Idempotent:
    call it at the end of any migration that adds such a foreign key (tests/test_security.py checks coverage)."""
    bind = op.get_bind()
    op.execute(SAME_ORG_FUNCTION)
    by_table: dict[str, list[tuple[str, str, str]]] = {}
    for child, col, parent, pcol in bind.exec_driver_sql(TENANT_FKS_SQL).all():
        by_table.setdefault(child, []).append((col, parent, pcol))
    for child, fks in by_table.items():
        cols = ", ".join(f'"{c}"' for c, _, _ in fks)
        args = ", ".join(f"'{x}'" for fk in fks for x in fk)
        op.execute(f'DROP TRIGGER IF EXISTS "{child}_same_org" ON "{child}"')
        op.execute(
            f'CREATE TRIGGER "{child}_same_org" AFTER INSERT OR UPDATE OF {cols} ON "{child}" '
            f"FOR EACH ROW EXECUTE FUNCTION enforce_same_org({args})"
        )
