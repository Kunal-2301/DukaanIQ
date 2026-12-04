"""Which system is authoritative for which data, and how each replicated table is synchronised.

Modes
* ``central`` - organisation, stores, roles/permissions, memberships, org settings and tax configuration. Written
              **only in the cloud**: the edge database refuses local writes to these tables (trigger raises
              "managed centrally") and the cloud rejects edge events for them, so a local server cannot change access
              rights or tax settings for the organisation. Streamed to edges like ``cfg``.
* ``cfg``   - centrally managed configuration. **Cloud is authoritative.** Cloud changes stream to edge servers
              (change_log -> pull) and overwrite the edge copy. Edits made on an edge are pushed with the row's previous
              version; the cloud applies them only if its row is unchanged since, otherwise records a conflict and keeps
              the cloud version (cloud wins; owner can review).
* ``tx``    - business transactions and ledgers created at a branch. **The branch's edge server is authoritative.**
              Pushed to the cloud and inserted with the same primary key. Never overwritten on conflict: a mismatch is
              recorded as a conflict and the cloud copy stays as it was.
* ``state`` - mutable operational state owned by the edge (stock level cache, batches, document number sequences).
              Edge wins; upserted by natural key (their serial ids are local to each database).

Not replicated: users (separate members stream), sessions, devices, permissions/units/regulatory parameters (seeded
by migrations on both sides), cloud-only intelligence/AI/document tables, and the sync tables themselves.

Customers are ``cfg`` with *derived* aggregate columns (credit balance, loyalty points, visits, spend): those are
ignored when comparing versions and recomputed on the cloud from the ledgers after every push.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Policy:
    table: str
    mode: str  # central | cfg | tx | state
    key: tuple[str, ...] = ("id",)  # identity used across databases
    exclude: tuple[str, ...] = ()  # columns never copied (database-local serial ids)
    derived: tuple[str, ...] = field(default=())  # ignored in version comparison (recomputed)


IGNORED_IN_COMPARE = ("updated_at",)

CUSTOMER_DERIVED = ("loyalty_points", "credit_balance", "visit_count", "total_spent", "first_visit_at", "last_visit_at")

_CENTRAL = [
    "organisations",
    "stores",
    "roles",
    "role_permissions",
    "memberships",
    "org_settings",
    "tax_configurations",
    "tax_configuration_history",
    "tax_rates",
    "subscriptions",  # plan snapshot: lets a local server enforce the same entitlements offline
]
_CFG = [
    "product_categories",
    "products",
    "product_barcodes",
    "product_unit_conversions",
    "price_history",
    "recipes",
    "recipe_items",
    "suppliers",
    "supplier_products",
    "expense_categories",
    "promotions",
    "dining_tables",
    "cash_registers",
    "business_events",
    "org_budgets",
    "compliance_requirements",  # the business's own checklist items (platform rows ship with migrations)
    "business_compliance",
    "food_licence_records",  # FSSAI number is printed on bills issued by the local server
]
_TX = [
    "sales",
    "sale_items",
    "payments",
    "sale_returns",
    "sale_return_items",
    "refunds",
    "register_sessions",
    "cash_movements",
    "stock_movements",
    "stock_adjustments",
    "stock_counts",
    "stock_count_items",
    "wastage_records",
    "stock_transfers",
    "stock_transfer_items",
    "goods_received_notes",
    "grn_items",
    "purchase_orders",
    "purchase_order_items",
    "purchase_requisitions",
    "purchase_requisition_items",
    "purchase_invoices",
    "purchase_invoice_items",
    "purchase_returns",
    "purchase_return_items",
    "supplier_payments",
    "supplier_prices",
    "supplier_quotations",
    "expenses",
    "customer_credit_entries",
    "loyalty_entries",
    "customer_feedback",
    "restaurant_orders",
    "restaurant_order_items",
    "kots",
    "audit_logs",
]

POLICIES: dict[str, Policy] = {
    **{t: Policy(t, "central") for t in _CENTRAL},
    "role_permissions": Policy("role_permissions", "central", key=("role_id", "permission_code")),
    "org_settings": Policy("org_settings", "central", key=("org_id", "key")),
    **{t: Policy(t, "cfg") for t in _CFG},
    "product_unit_conversions": Policy("product_unit_conversions", "cfg", key=("product_id", "unit_code")),
    "customers": Policy("customers", "cfg", derived=CUSTOMER_DERIVED),
    **{t: Policy(t, "tx") for t in _TX},
    "stock_levels": Policy("stock_levels", "state", key=("store_id", "product_id"), exclude=("id",)),
    "document_sequences": Policy(
        "document_sequences", "state", key=("store_id", "doc_type", "fiscal_year"), exclude=("id",)
    ),
    "inventory_batches": Policy("inventory_batches", "state"),
}

# State that a new edge server needs for its own store at bootstrap (besides all cfg tables of the organisation).
STORE_BOOTSTRAP = ("stock_levels", "inventory_batches", "document_sequences", "stock_movements")

# Tenant tables deliberately NOT replicated (tests/test_sync.py::test_00 fails if a tenant table is in neither list).
CLOUD_ONLY = frozenset(
    {
        # computed on the cloud from synced transactions; read through the cloud API
        "forecasts",
        "forecast_predictions",
        "demand_features",
        "model_evaluations",
        "model_registry_records",
        "basket_associations",
        "data_quality_events",
        "recommendations",
        "recommendation_feedback",
        # AI copilot and document intelligence run against the cloud
        "ai_conversations",
        "ai_messages",
        "ai_tool_calls",
        "ai_usage_records",
        "document_uploads",
        "extracted_document_fields",
        "document_processing_jobs",
        # sync bookkeeping (each side keeps its own) and node registry
        "sync_outbox",
        "sync_inbox",
        "sync_cursors",
        "sync_conflicts",
        "change_log",
        "edge_nodes",
        # local operational logs; `devices` is not used by any module yet (revisit when POS device pairing lands)
        "system_events",
        "devices",
        # commercial / platform: managed on the cloud (subscriptions themselves replicate as `central`)
        "subscription_events",
        "software_licences",
        "support_requests",
        "support_messages",
        # recomputed on each side from the replicated records
        "compliance_alerts",
    }
)


def get(table: str) -> Policy:
    try:
        return POLICIES[table]
    except KeyError as e:
        raise ValueError(f"table {table!r} is not replicated") from e


def streamed(p: Policy) -> bool:
    """Cloud -> edge (change_log / snapshot)."""
    return p.mode in ("central", "cfg")


def compare_ignore(p: Policy) -> list[str]:
    return [*IGNORED_IN_COMPARE, *p.exclude, *p.derived]


def ordered(tables: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """Replicated tables in foreign-key dependency order (parents first)."""
    import app.models_registry  # noqa: F401
    from app.core.db import Base

    want = set(tables) if tables is not None else set(POLICIES)
    return [t.name for t in Base.metadata.sorted_tables if t.name in want]
