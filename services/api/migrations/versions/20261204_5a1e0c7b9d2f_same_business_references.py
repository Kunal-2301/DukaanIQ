"""same-business references

Every foreign key between two tenant tables now also requires both rows to belong to the same business (or the
referenced row to be a shared platform row). Fails loudly if existing data already violates it.

Revision ID: 5a1e0c7b9d2f
Revises: d33e51d247c9
Create Date: 2026-12-04 11:30:00
"""

from collections.abc import Sequence

from alembic import op

from migrations.rls import TENANT_FKS_SQL, install_same_org_checks

revision: str = "5a1e0c7b9d2f"
down_revision: str | None = "d33e51d247c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    bad = []
    for child, col, parent, pcol in bind.exec_driver_sql(TENANT_FKS_SQL).all():
        n = bind.exec_driver_sql(
            f'SELECT count(*) FROM "{child}" c JOIN "{parent}" p ON c."{col}" = p."{pcol}" '
            "WHERE p.org_id IS NOT NULL AND c.org_id <> p.org_id"
        ).scalar()
        if n:
            bad.append(f"{child}.{col} -> {parent}: {n}")
    if bad:
        raise RuntimeError("Rows reference another business's rows; fix them before upgrading: " + "; ".join(bad))
    install_same_org_checks()


def downgrade() -> None:
    bind = op.get_bind()
    for (child,) in bind.exec_driver_sql(
        "SELECT DISTINCT event_object_table FROM information_schema.triggers WHERE trigger_name LIKE '%\\_same\\_org'"
    ).all():
        op.execute(f'DROP TRIGGER IF EXISTS "{child}_same_org" ON "{child}"')
    op.execute("DROP FUNCTION IF EXISTS enforce_same_org()")
