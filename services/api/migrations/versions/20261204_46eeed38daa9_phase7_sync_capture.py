"""phase7 sync capture

Revision ID: 46eeed38daa9
Revises: c80ec1f3c00f
Create Date: 2026-12-04 09:12:34.562165

Trigger-based change capture for edge <-> cloud synchronisation (see docs/SYNC_DESIGN.md). The outbox/inbox/change
log tables had no data yet and are recreated with the new event shape.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations.rls import enable_tenant_rls

revision: str = "46eeed38daa9"
down_revision: str | None = "c80ec1f3c00f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, mode, key columns) - snapshot of app/sync/policy.py at this revision
REPLICATED = [
    ("organisations", "central", ("id",)),
    ("customers", "cfg", ("id",)),
    ("expense_categories", "cfg", ("id",)),
    ("org_settings", "central", ("org_id", "key")),
    ("product_categories", "cfg", ("id",)),
    ("roles", "central", ("id",)),
    ("stores", "central", ("id",)),
    ("suppliers", "cfg", ("id",)),
    ("tax_configuration_history", "central", ("id",)),
    ("tax_configurations", "central", ("id",)),
    ("tax_rates", "central", ("id",)),
    ("audit_logs", "tx", ("id",)),
    ("business_events", "cfg", ("id",)),
    ("cash_registers", "cfg", ("id",)),
    ("dining_tables", "cfg", ("id",)),
    ("document_sequences", "state", ("store_id", "doc_type", "fiscal_year")),
    ("expenses", "tx", ("id",)),
    ("memberships", "central", ("id",)),
    ("org_budgets", "cfg", ("id",)),
    ("products", "cfg", ("id",)),
    ("promotions", "cfg", ("id",)),
    ("purchase_orders", "tx", ("id",)),
    ("role_permissions", "central", ("role_id", "permission_code")),
    ("stock_adjustments", "tx", ("id",)),
    ("stock_counts", "tx", ("id",)),
    ("stock_transfers", "tx", ("id",)),
    ("supplier_quotations", "tx", ("id",)),
    ("goods_received_notes", "tx", ("id",)),
    ("inventory_batches", "state", ("id",)),
    ("price_history", "cfg", ("id",)),
    ("product_barcodes", "cfg", ("id",)),
    ("product_unit_conversions", "cfg", ("product_id", "unit_code")),
    ("purchase_order_items", "tx", ("id",)),
    ("purchase_requisitions", "tx", ("id",)),
    ("recipes", "cfg", ("id",)),
    ("register_sessions", "tx", ("id",)),
    ("stock_count_items", "tx", ("id",)),
    ("stock_levels", "state", ("store_id", "product_id")),
    ("stock_transfer_items", "tx", ("id",)),
    ("supplier_prices", "tx", ("id",)),
    ("supplier_products", "cfg", ("id",)),
    ("cash_movements", "tx", ("id",)),
    ("grn_items", "tx", ("id",)),
    ("purchase_invoices", "tx", ("id",)),
    ("purchase_requisition_items", "tx", ("id",)),
    ("purchase_returns", "tx", ("id",)),
    ("recipe_items", "cfg", ("id",)),
    ("sales", "tx", ("id",)),
    ("stock_movements", "tx", ("id",)),
    ("wastage_records", "tx", ("id",)),
    ("customer_credit_entries", "tx", ("id",)),
    ("customer_feedback", "tx", ("id",)),
    ("loyalty_entries", "tx", ("id",)),
    ("payments", "tx", ("id",)),
    ("purchase_invoice_items", "tx", ("id",)),
    ("purchase_return_items", "tx", ("id",)),
    ("restaurant_orders", "tx", ("id",)),
    ("sale_items", "tx", ("id",)),
    ("sale_returns", "tx", ("id",)),
    ("supplier_payments", "tx", ("id",)),
    ("kots", "tx", ("id",)),
    ("refunds", "tx", ("id",)),
    ("sale_return_items", "tx", ("id",)),
    ("restaurant_order_items", "tx", ("id",)),
]

CAPTURE_FN = """
CREATE OR REPLACE FUNCTION sync_capture() RETURNS trigger
LANGUAGE plpgsql SET timezone = 'UTC' AS $$
DECLARE
  sync_role text := coalesce(current_setting('app.sync_role', true), '');
  mode text := TG_ARGV[0];
  rec jsonb; old_rec jsonb; new_rec jsonb;
  org uuid; cur uuid; bypass boolean;
  pk jsonb := '{}'::jsonb;
  i int;
BEGIN
  IF sync_role = '' THEN RETURN NULL; END IF;
  IF sync_role = 'edge' AND coalesce(current_setting('app.sync_applying', true), '') = 'on' THEN RETURN NULL; END IF;
  IF sync_role = 'edge' AND mode = 'central' THEN
    RAISE EXCEPTION 'managed centrally: % can only be changed in the cloud', TG_TABLE_NAME
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF sync_role = 'cloud' AND mode NOT IN ('cfg', 'central') THEN RETURN NULL; END IF;
  IF TG_OP IN ('UPDATE', 'DELETE') THEN old_rec := to_jsonb(OLD); END IF;
  IF TG_OP IN ('INSERT', 'UPDATE') THEN new_rec := to_jsonb(NEW); END IF;
  IF TG_OP = 'UPDATE' AND old_rec = new_rec THEN RETURN NULL; END IF;
  rec := coalesce(new_rec, old_rec);
  IF TG_TABLE_NAME = 'organisations' THEN org := (rec->>'id')::uuid; ELSE org := (rec->>'org_id')::uuid; END IF;
  cur := NULLIF(current_setting('app.current_org_id', true), '')::uuid;
  bypass := coalesce(current_setting('app.rls_bypass', true), '') = 'on';
  -- rows written outside their tenant context (only possible for a new organisation row) are not captured
  IF org IS NULL OR (cur IS DISTINCT FROM org AND NOT bypass) THEN RETURN NULL; END IF;
  FOR i IN 1 .. TG_NARGS - 1 LOOP
    pk := pk || jsonb_build_object(TG_ARGV[i], rec -> TG_ARGV[i]);
  END LOOP;
  IF sync_role = 'edge' THEN
    INSERT INTO sync_outbox (org_id, store_id, table_name, op, pk, row_data, old_data, txid)
    VALUES (org, (rec->>'store_id')::uuid, TG_TABLE_NAME, left(TG_OP, 1), pk, new_rec, old_rec, txid_current());
  ELSE
    IF NOT EXISTS (SELECT 1 FROM edge_nodes WHERE org_id = org AND status = 'active') THEN RETURN NULL; END IF;
    -- serialise change_log writers per organisation until commit, so positions are allocated in commit order and an
    -- edge cursor can never skip a change that commits later with a lower position
    PERFORM pg_advisory_xact_lock(hashtext('dukaaniq.change_log'), hashtext(org::text));
    INSERT INTO change_log (org_id, table_name, op, pk, row_data, origin_node_id, txid)
    VALUES (org, TG_TABLE_NAME, left(TG_OP, 1), pk, new_rec,
            NULLIF(current_setting('app.sync_origin_node', true), '')::uuid, txid_current());
  END IF;
  RETURN NULL;
END $$;
"""


def _create_streams() -> None:
    op.create_table(
        "sync_outbox",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("event_id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False, unique=True),
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("store_id", sa.UUID(), nullable=True),
        sa.Column("table_name", sa.String(60), nullable=False),
        sa.Column("op", sa.String(1), nullable=False),
        sa.Column("pk", postgresql.JSONB(), nullable=False),
        sa.Column("row_data", postgresql.JSONB(), nullable=True),
        sa.Column("old_data", postgresql.JSONB(), nullable=True),
        sa.Column("txid", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(10), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("result", sa.String(12), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sync_outbox_pending", "sync_outbox", ["status", "next_attempt_at", "seq"])
    op.create_table(
        "sync_inbox",
        sa.Column("event_id", sa.UUID(), primary_key=True),
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("source_node_id", sa.UUID(), nullable=True),
        sa.Column("node_seq", sa.BigInteger(), nullable=True),
        sa.Column("table_name", sa.String(60), nullable=False),
        sa.Column("op", sa.String(1), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "change_log",
        sa.Column("position", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("table_name", sa.String(60), nullable=False),
        sa.Column("op", sa.String(1), nullable=False),
        sa.Column("pk", postgresql.JSONB(), nullable=False),
        sa.Column("row_data", postgresql.JSONB(), nullable=True),
        sa.Column("origin_node_id", sa.UUID(), nullable=True),
        sa.Column("txid", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for t in ("sync_outbox", "sync_inbox", "change_log"):
        enable_tenant_rls(t)


def upgrade() -> None:
    for t in ("sync_outbox", "sync_inbox", "change_log"):
        op.drop_table(t)
    _create_streams()
    op.add_column("edge_nodes", sa.Column("schema_rev", sa.String(length=40), nullable=True))
    op.add_column("edge_nodes", sa.Column("last_pull_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("edge_nodes", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column("edge_nodes", sa.Column("created_by", sa.UUID(), nullable=True))
    op.create_foreign_key(op.f("fk_edge_nodes_created_by_users"), "edge_nodes", "users", ["created_by"], ["id"])
    op.add_column("sync_conflicts", sa.Column("node_id", sa.UUID(), nullable=True))
    op.add_column("sync_conflicts", sa.Column("store_id", sa.UUID(), nullable=True))
    op.add_column("sync_conflicts", sa.Column("pk", postgresql.JSONB(), server_default="{}", nullable=False))
    op.add_column("sync_conflicts", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("sync_conflicts", "entity_type", type_=sa.String(length=60), existing_nullable=False)
    op.execute(CAPTURE_FN)
    for table, mode, keys in REPLICATED:
        args = ", ".join(f"'{a}'" for a in (mode, *keys))
        op.execute(
            f"CREATE TRIGGER {table}_sync AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION sync_capture({args})"
        )


def downgrade() -> None:
    for table, _mode, _keys in REPLICATED:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_sync ON {table}")
    op.execute("DROP FUNCTION IF EXISTS sync_capture()")
    op.alter_column("sync_conflicts", "entity_type", type_=sa.String(length=40), existing_nullable=False)
    for c in ("resolved_at", "pk", "store_id", "node_id"):
        op.drop_column("sync_conflicts", c)
    op.drop_constraint(op.f("fk_edge_nodes_created_by_users"), "edge_nodes", type_="foreignkey")
    for c in ("created_by", "last_error", "last_pull_at", "schema_rev"):
        op.drop_column("edge_nodes", c)
    # streams are recreated empty in the new shape; the previous revision's shape is restored by re-running its DDL
    for t in ("sync_outbox", "sync_inbox", "change_log"):
        op.drop_table(t)
    op.create_table(
        "sync_outbox",
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id"), nullable=False, index=True),
        sa.Column("seq", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.UUID(), nullable=False, unique=True),
        sa.Column("store_id", sa.UUID(), sa.ForeignKey("stores.id"), nullable=True),
        sa.Column("aggregate_type", sa.String(40), nullable=False),
        sa.Column("aggregate_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sync_outbox_pending", "sync_outbox", ["status", "next_attempt_at"])
    op.create_table(
        "sync_inbox",
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id"), nullable=False, index=True),
        sa.Column("event_id", sa.UUID(), primary_key=True),
        sa.Column("source_node_id", sa.UUID(), nullable=True),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("aggregate_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "change_log",
        sa.Column("org_id", sa.UUID(), sa.ForeignKey("organisations.id"), nullable=False, index=True),
        sa.Column("position", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for t in ("sync_outbox", "sync_inbox", "change_log"):
        enable_tenant_rls(t)
