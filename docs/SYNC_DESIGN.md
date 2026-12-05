# Edge ↔ cloud synchronisation

DukaanIQ can run a **local business server** ("edge node") inside a shop: the same API and a local Postgres. POS
terminals talk only to the local server, so billing works with no internet. A sync agent next to it exchanges data with
the cloud whenever the link is up. This document describes what moves, who is authoritative, and what happens on
conflicts and failures.

Code: `services/api/app/sync/` (`policy.py`, `apply.py`, `service.py`, `router.py`, `agent.py`, `guard.py`), trigger
function in `migrations/versions/20261204_46eeed38daa9_phase7_sync_capture.py`. Tests: `tests/test_sync.py`.

## Topology

```
POS devices ──LAN──> edge API ──> edge Postgres ──(triggers)──> sync_outbox
                                        ^                          │
                                        │ apply (no re-capture)    │ push (HTTPS, node secret)
                                        │                          v
                           pull <── change_log <──(triggers)── cloud Postgres <── cloud API (owners, admin, AI)
```

* One edge node per store. It is registered by the owner on the cloud (`POST /sync/nodes`, permission `sync.manage`).
  The node secret is shown once. Only its SHA-256 hash is stored, and comparison is constant-time.
* Every request from the node carries `X-Node-Id`, `Authorization: Bearer <secret>` and `X-Schema-Rev` (the Alembic
  revision). A schema mismatch is refused with `409 schema_mismatch`, so edge and cloud must run the same migration
  level before they exchange rows.
* The node's organisation and store come from its registration, never from the request. Every pushed row is checked
  against them: rows for another organisation or store, and rows for centrally managed tables, are `rejected`.

## Change capture

Changes are captured by a Postgres `AFTER INSERT/UPDATE/DELETE` row trigger (`sync_capture()`) on 64 business tables.
Using a trigger rather than application code means no code path can forget to emit an event, including ORM cascades
and bulk updates. Its behaviour depends on `app.sync_role`, which the app sets per transaction from
`DEPLOYMENT_MODE`:

| Role    | Behaviour |
|---------|-----------|
| `edge`  | Writes each row change (new row, old row, primary key, `txid_current()`) to `sync_outbox`. Skipped while the agent applies cloud data (`app.sync_applying = on`), so pulled data is never echoed back. Writes to centrally managed tables raise `managed centrally`, and the API turns this into `403 managed_centrally`. |
| `cloud` | Writes changes to config and central tables to `change_log`, but only for organisations that have an active edge node. Writers take a per-organisation advisory lock, so `change_log` positions follow commit order and a reader can never skip a position that commits late. Events applied from a node carry that node as `origin_node_id`, and that node does not pull them back. |
| (unset) | Nothing is captured: scripts, tests and single-site cloud deployments behave as before. |

Rows are serialised by Postgres itself (`to_jsonb(row)::text`) and sent as text. They are applied with
`jsonb_populate_record(NULL::<table>, …)`, so every value is cast by the target column type: numbers never pass through
floats. Versions are compared after normalising both sides through the row type, ignoring `updated_at` and any
derived columns.

## Authority per table (`app/sync/policy.py`)

| Mode | Tables | Who writes | On conflict |
|------|--------|-----------|-------------|
| **central** | organisations, stores, roles, role_permissions, memberships, org_settings, tax configuration and rates | Cloud only. The edge database refuses writes (trigger). | Not applicable |
| **cfg** | products, categories, barcodes, unit conversions, price history, recipes, suppliers, supplier products, expense categories, promotions, dining tables, cash registers, business events, budgets, customers | Both. The cloud is authoritative. | The edge sends each update with the row it replaced. If the cloud's current row differs, the edge's change is **not applied**, a conflict is recorded with resolution `cloud_wins`, and the edge converges on its next pull. |
| **tx** | sales, items, payments, returns, refunds, register sessions, cash movements, stock movements, adjustments, counts, wastage, transfers, GRNs, purchase orders, requisitions, purchase invoices and returns, supplier payments, supplier prices and quotations, expenses, customer credit and loyalty ledgers, feedback, restaurant orders and KOTs, audit logs | The edge, for its own store | **Never overwritten.** A differing row with the same id, or an update whose "before" row does not match the cloud, is recorded as an open conflict for a person to review. The cloud row stays as it is. |
| **state** | stock_levels (key store+product), document_sequences (store+type+fiscal year), inventory_batches | The edge, for its own store | The edge wins (upsert). These are caches or counters derived from the edge's own ledger, so the edge is right by definition. |

Users (with password hashes, needed for offline login) and memberships are pulled from the cloud. Users can only be
changed on the cloud.

**Single-writer rule.** Once a store has an active edge node, the cloud API refuses to create sales, voids, returns,
stock movements and purchase orders for that store (`409 store_managed_by_edge`). Without this rule, two databases
could both issue bill numbers or move the same stock. Owners keep full cloud access to reporting, analytics,
intelligence and configuration.

AI and analytics outputs (forecasts, recommendations) are computed on the cloud from the pushed transactions. They stay
suggestions: applying a price recommendation changes `products` (cfg), and that change reaches the edge through the
normal pull.

## Push (edge → cloud)

1. The agent reads the oldest pending outbox events, taking **whole local transactions only** (all events of each
   `txid`), and sends them in local order (`POST /sync/push`, at most `MAX_PUSH` events).
2. The cloud groups the events by source transaction and orders the groups by their last sequence number. A
   transaction that saw another's committed rows wrote after that commit, so this order respects dependencies even
   when concurrent transactions interleave.
3. Each group is applied in a savepoint. Each event's id is recorded in `sync_inbox`. An event id that was already
   received is not applied again: its original outcome is reported back with `replayed: true`. This is what prevents
   duplicate sales, payments and stock movements when a response is lost and the edge retries.
4. If any event in a group fails validation, the **whole group is rejected**. Part of a bill is never applied.
5. If a database error occurs (for example a row whose parent has not arrived yet), that group gets `retry` and the
   rest of the batch gets `deferred`. Nothing after it is applied out of order.
6. Customer aggregates (credit balance, loyalty points, visits, totals) are **recomputed on the cloud from the
   ledgers** for every customer touched. They are never taken from the edge's copy. They then stream back to every edge.

Agent bookkeeping per event: `applied`, `duplicate` and `conflict` mark the event `sent`. `rejected` marks it `dead`.
`retry` and network failures leave it `pending`, with exponential backoff (2 s doubling to a 5 min cap, ±20 % jitter)
applied to the head of the queue only, so order is preserved. After 20 attempts an event is parked as `dead`, so one
poisoned event cannot block the queue forever. Dead events are visible in `/sync/local-status` and need an operator.

## Pull (cloud → edge)

* **Bootstrap** (first start): `GET /sync/snapshot` returns the current `change_log` position and the tables to copy,
  parents first. The agent copies members, then every cfg and central table for the organisation, then this store's
  stock levels, batches, document sequences and stock movements, paging through `GET /sync/snapshot/{table}`. The
  cursor is set to the position read *before* copying, so changes made during the copy are pulled again.
  Re-applying them is harmless.
* **Incremental**: `GET /sync/pull?after=<cursor>` returns changes up to the `change_log` head, which is read first.
  Each change is applied in its own savepoint. A change that cannot be applied is logged locally as a sync conflict,
  and the stream continues.
* The edge applies cloud rows by overwriting them (the cloud is authoritative for everything it streams).

## Observability

* Edge: `GET /sync/local-status` reports pending, sent and dead counts, the oldest pending event, the last error and
  the cursors. The `SYNC_PENDING` gauge and the `SYNC_EVENTS{direction,outcome}` counter are exported to Prometheus (`dukaaniq_sync_outbox_pending`, `dukaaniq_sync_events_total`).
* Cloud: `GET /sync/nodes` reports node health (`ok`, `backlog`, `offline`, `never_connected`, `revoked`), last
  push, pull and heartbeat, reported backlog, app and schema version, and last error. `GET /sync/conflicts` and
  `POST /sync/conflicts/{id}/resolve` let an owner review conflicts. Node registration, revocation and conflict
  resolution are audited.

## Tested (`tests/test_sync.py`, two real Postgres databases)

* Bootstrap, then login on the local server with cloud credentials. The edge stock equals the cloud's, and applying
  cloud data creates no outbox echo.
* Offline billing, including a credit sale to a customer created offline. A POS retry with the same `client_txn_id`
  still creates one sale. Failed sync attempts back off, and no request is sent while backing off.
* Recovery: the cloud ends up with exactly the edge's sales (same ids and bill numbers), the same stock, and a credit
  balance recomputed from the ledger. Replaying every event changes nothing.
* A cloud price change reaches the edge. Concurrent product renames give a recorded conflict, the cloud version wins,
  and the edge converges.
* A forged update to a pushed sale is recorded as an open conflict, and the cloud sale is unchanged.
* Changing central data on the edge returns 403, with nothing queued.
* A wrong node secret returns 401. Rows for another organisation or store, and rows for central tables, are rejected.
  Other tenants see none of it.
* **Real disconnection**: the cloud runs as a separate uvicorn process. It is stopped while the shop bills (the agent
  gets connection refused) and then restarted. Every bill arrives exactly once and the stock matches.

## Limitations (known, not hidden)

* **Offline POS device queue**: a POS device that cannot reach its server (the LAN is down, or a cloud-only shop
  loses the internet) keeps billing from its own copy of the catalogue and queues bills in IndexedDB; they are sent
  oldest first when the server is reachable, and the server's idempotent `client_txn_id` makes every retry safe
  (proven in the browser test `apps/web/e2e/billing.spec.ts`). Limits: queued bills live in that browser's storage
  (clearing the site's data before they are sent loses them; the POS shows how many are waiting but does not stop
  the browser from being closed), stock shown on the device is its last copy, and such bills keep a device number
  (`<prefix><store>/OFF/<device>/<n>`) instead of the store's running sequence.
* **Inter-branch transfers** between two edge-managed stores: transactions are not streamed between edges, so the
  receiving store's local server never sees the outgoing transfer. Record transfers on the cloud for stores without an
  edge node, or as an adjustment at each end.
* **Cloud-only records for an edge store**: purchase invoices without stock receipt, expenses and supplier payments
  recorded on the cloud stay on the cloud. They are in cloud reports but not in that store's local reports. Accepting a
  replenishment recommendation that would create a purchase order for an edge-managed store is refused with
  `store_managed_by_edge`. Create the PO on the local server.
* **Customers shared across branches**: each edge updates its local copy of a customer's aggregates from its own sales.
  The cloud's value, recomputed from all ledgers, replaces it on the next pull (eventual consistency, normally
  seconds). A customer could briefly exceed a credit limit if they buy on credit at two offline branches at once.
* **Event ids are the idempotency key.** Re-sending the same row changes under new event ids (for example by
  hand-editing the outbox) is not deduplicated. Inserts later updated in the same transaction would show up as
  conflicts, and old stock and counter states would overwrite newer ones. The outbox is kept with the database in
  backups, so a restore resends the original ids.
* **Restoring an edge from an old backup** after it had already synced is not automated: the restored edge lacks the
  bills it sent after the backup. Re-bootstrap such a node (register a new node, start from an empty local database).
* **Schema upgrades** must be applied to the cloud and its edges together: sync pauses (`schema_mismatch`) until the
  revisions match again.
* Edge-local reports cover only that store's own transactions. Consolidated multi-branch analytics live on the cloud.
