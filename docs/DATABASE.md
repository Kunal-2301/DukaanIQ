# Database

PostgreSQL 15+ (developed and tested on 17). Schema changes only through Alembic migrations in
`services/api/migrations/versions/`. Every table, with its tenancy, protections, sync mode and references, is listed
in the generated [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).

## Roles

| Role | Used by | Rights |
|---|---|---|
| admin / owner (`dukaaniq_admin`) | migrations (`DATABASE_ADMIN_URL`), backups, the demo seed and reset | Owns the schema. |
| app (`dukaaniq_app`) | the API, worker and sync agent (`DATABASE_URL`) | `NOSUPERUSER NOBYPASSRLS`; SELECT/INSERT/UPDATE/DELETE on tables (re-granted by every migration run), SELECT only on `alembic_version`. |

The bundled Postgres container creates the app role (`infrastructure/docker/postgres/init.sh`). On a managed
Postgres, create it yourself before the first migration:

```sql
CREATE ROLE dukaaniq_app LOGIN PASSWORD '…' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
```

## Tenancy

* Every business-owned table has `org_id UUID NOT NULL`; branch-level tables also have `store_id`.
* Row-level security is enabled **and forced** on all of them, with the policy `tenant_isolation`:
  `org_id = current_setting('app.current_org_id')`. The application sets that value per transaction
  (`set_config(…, true)` in the session's `after_begin` hook) from the validated membership. A few tables also allow
  `org_id IS NULL` rows: shared platform data such as the compliance catalogue.
* Platform staff routes (`/admin`) set `app.rls_bypass = on` for their transaction; every write there is audited.
* `tests/test_rls_coverage` fails if a table with `org_id` lacks RLS.
* **Same-business references**: PostgreSQL checks foreign keys without RLS, so a client-sent id could point at
  another business's row. Every foreign key between business tables (134) therefore has a trigger
  (`<table>_same_org`, function `enforce_same_org()`) that refuses the write unless both rows belong to the same
  business (or the referenced row is shared platform data). The API answers 422 `invalid_reference`. A migration that
  adds such a foreign key must end with `install_same_org_checks()`; a test enforces it.

## Money, quantities and time

| Kind | Type | Rule |
|---|---|---|
| Money | `NUMERIC(14,2)` | `Decimal` in Python, rounded half-up (`app.core.money.q2`). JSON carries money as strings. |
| Quantity | `NUMERIC(16,4)` | `q4`; fractional quantities only for units that allow them (kg, g, l, ml). |
| Unit cost | `NUMERIC(16,6)` | Moving weighted-average cost keeps 6 decimals. |
| Timestamps | `timestamptz` (UTC) | Business days and reports use the business's timezone (default Asia/Kolkata). |
| Ids | `uuid` (v7) | Time-ordered, created by any server or device without coordination. |

Bill totals are rounded to the rupee by default (`round_off` is stored separately).

## Ledgers and immutability

* `stock_movements` is the inventory ledger: every receipt, sale, return, transfer, adjustment, wastage and count
  posting is a row. It is append-only. `stock_levels` is a cache of on-hand quantity and average cost per product
  and store, updated in the same transaction under `SELECT … FOR UPDATE`; a reconciliation endpoint and the
  recovery drill compare it with the ledger.
* Valuation is moving weighted-average cost (WAC). Cost of goods sold uses the average at the moment of sale.
* Negative stock is allowed (billing must never block); it is flagged as a warning and a data-quality signal.
* Append-only tables (trigger `<table>_append_only` → "record a reversal/adjustment instead"): the stock ledger,
  audit log, price history, supplier price observations, customer credit and loyalty entries, refunds, tax
  configuration history, AI tool calls and usage, recommendation feedback, subscription events, support messages and
  extracted document field history; see the *Protection* column of
  [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).
* Financial records are corrected, not edited: sales are voided or returned (credit notes), expenses are voided,
  purchase invoices are returned. Amount columns are never updated in place.
* Idempotency: sales, payments, GRNs, expenses and stock movements accept a client transaction id, unique per
  business. A repeated request returns the first result.
* Document numbers (bills, credit notes, POs) come from `document_sequences`, per store and series, under a row
  lock. A POS device working offline may print its own provisional number.

## Main relationships

```
organisations ─┬─ stores ─┬─ stock_levels, inventory_batches, document_sequences, cash_registers ─ register_sessions
               │          └─ dining_tables ─ restaurant_orders ─ kots
               ├─ memberships ─ users (roles ─ role_permissions ─ permissions)
               ├─ product_categories ─ products ─┬─ product_barcodes, product_unit_conversions, price_history
               │                                 ├─ products (variants: parent_id)
               │                                 └─ recipes ─ recipe_items ─ products (ingredients)
               ├─ suppliers ─┬─ supplier_products, supplier_prices, supplier_payments
               │             └─ purchase_orders ─ goods_received_notes ─ purchase_invoices, purchase_returns
               ├─ customers ─ customer_credit_entries
               ├─ sales ─┬─ sale_items (─ products, promotions), payments
               │         └─ sale_returns ─ sale_return_items
               ├─ stock_movements (─ products, stores; reference_type/reference_id → the source document)
               ├─ expenses ─ expense_categories
               ├─ forecasts ─ forecast_predictions; recommendations ─ recommendation_feedback
               ├─ ai_conversations ─ ai_messages, ai_tool_calls; ai_usage_records
               └─ document_uploads ─ extracted_document_fields
```

(Abridged; the generated schema page lists every table's references.)

## Sync capture

On replicated tables an `AFTER INSERT OR UPDATE OR DELETE` trigger runs `sync_capture(mode, key columns)` and
writes the change, in commit order per business, to `sync_outbox` on a local server or `change_log` in the cloud.
The capture role comes from the connection (`Database(..., sync_role=…)`); scripts that open a bare connection
capture nothing. A new business table must be added to `app/sync/policy.py` (`POLICIES` or `CLOUD_ONLY`); if it is
replicated, its migration also creates the trigger. `tests/test_sync.py::test_00` enforces this. Design:
[SYNC_DESIGN.md](SYNC_DESIGN.md).

## Migrations

```bash
cd services/api
uv run alembic upgrade head          # uses DATABASE_ADMIN_URL; re-applies grants to the app role
uv run alembic revision -m "..."     # new migration; tenant tables call enable_tenant_rls() (migrations/rls.py)
```

Deployments run migrations as an explicit step, never on start (cloud: `docker compose run --rm migrate`; local
server: `upgrade.sh`). Take a backup first ([DEPLOYMENT.md](DEPLOYMENT.md)).

## Demo data

`uv run python -m app.scripts.seed_demo --reset` creates four synthetic businesses (names start with `[DEMO]`,
flagged `is_demo`; every sale they make is flagged too, and forecasts on them are marked as synthetic). `--reset`
deletes only businesses that are both flagged and named that way, plus the `demo.*@example.com` accounts. It needs
the owner role: it turns triggers off for its own transaction (`session_replication_role`), which a managed Postgres
may restrict.
