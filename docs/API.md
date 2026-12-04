# API

A JSON-over-HTTPS API under `/api/v1`. Every running API serves its OpenAPI document at `/api/v1/openapi.json` and
interactive docs at `/docs`. The list of all operations, with the permission each needs, is generated from the code
in [API_REFERENCE.md](API_REFERENCE.md). This page covers the conventions they share.

## Authentication

```http
POST /api/v1/auth/register   {"full_name", "email", "password"}            -> 201 tokens
POST /api/v1/auth/login      {"email", "password", "device_label"?}         -> 200 tokens
POST /api/v1/auth/refresh    {"refresh_token"}                              -> 200 new tokens (the old refresh token stops working)
POST /api/v1/auth/logout                                                    -> revokes the session
POST /api/v1/auth/switch-org {"org_id"}                                     -> tokens whose default business is org_id
GET  /api/v1/auth/me                                                        -> user and memberships
```

Tokens: `{"access_token", "refresh_token", "token_type": "bearer", "expires_in", "active_org_id"}`. Send
`Authorization: Bearer <access_token>` on every other call. Access tokens last `ACCESS_TOKEN_MINUTES` (30) and are
checked against their session on every request, so logout and session revocation take effect immediately. Login
and registration are rate-limited per client IP.

After registering, `POST /api/v1/orgs` creates the business (with its first store, owner role and vertical
defaults) and returns tokens for it.

## Choosing the business and store

| Header | Meaning |
|---|---|
| `X-Org-Id` | The business to act in. Defaults to the token's business. The API checks that the user has an active membership there; otherwise 403 `not_a_member`. |
| `X-Store-Id` | The store, for store-scoped routes (*Scope: store* in the reference). Checked against the business and the member's store restrictions. If omitted and the user can access exactly one store, that store is used; otherwise 422 `store_required`. |

Ids in paths and bodies that belong to another business behave as if they did not exist (404, or 422
`invalid_reference` for references in a body).

## Permissions

Each business member has one role: a copy of a template (`owner`, `business_admin`, `store_manager`, `cashier`,
`inventory_manager`, `accountant`, `procurement_manager`, `analyst`) or a custom role. Roles carry permission codes
such as `sales.create` or `reports.financial`, and limits such as the largest discount a cashier may give. A missing
permission is 403 `forbidden` with `details.missing`. Platform routes under `/admin` need a platform role
(`super_admin` or `support`) instead.

## Requests and responses

* **Money, quantities and rates are strings** in JSON (`"199.00"`, `"0.500"`): they are `Decimal` on the server,
  never floats. Send them as strings too.
* **Dates** are ISO 8601; datetimes must include a timezone (`2026-11-08T19:30:00+05:30`).
* **Lists** that can grow return a page: `{"items": [...], "total", "limit", "offset"}`. Query parameters: `limit`
  (1–500, default 50), `offset`, `q` (search), `sort` (`field` or `-field`, from a fixed list per route).
* **Idempotency**: sales, returns, GRNs, expenses, stock operations and restaurant bills take a `client_txn_id` (8+ characters, a
  UUID is ideal). Repeating a request with the same id returns the first result instead of recording it twice, so a
  POS can retry safely after a timeout.
* **Body size**: JSON bodies up to `MAX_REQUEST_MB` (4 MiB), uploads up to `MAX_UPLOAD_MB`; larger requests get 413
  before the body is read.
* Every response carries `X-Request-Id` (send your own to correlate logs).

## Errors

Every error has the same shape:

```json
{"error": {"code": "payment_mismatch", "message": "Payments ₹190.00 must equal the bill total ₹199.00", "details": {"grand_total": "199.00"}}}
```

`message` is written for the person using the app; `code` is stable for programs. Common codes:

| Status | Code | When |
|---|---|---|
| 401 | `unauthorized`, `token_expired`, `session_revoked`, `invalid_credentials` | Missing or bad token, expired access token (refresh it), logged-out session, wrong email or password |
| 403 | `forbidden` | The role lacks a permission (`details.missing`) |
| 403 | `not_a_member`, `org_suspended` | No active membership in the business; the business is suspended |
| 403 | `feature_not_in_plan`, `plan_limit_reached`, `plan_restricted` | Premium feature or growth limit of the plan. Billing, stock, returns and exports are never blocked. |
| 403 | `managed_centrally` | On a local server: this setting can only be changed in the cloud |
| 404 | `not_found` | Unknown id, or an id of another business |
| 409 | `conflict`, `integrity_conflict`, `sku_taken`, `email_taken`, … | The change conflicts with existing data |
| 409 | `store_managed_by_edge` | In the cloud: this store's transactions are recorded by its local server |
| 413 | `http_error` | Request body too large |
| 422 | `validation_failed` | Schema validation (`details.errors` lists fields) or a business rule (`message` explains) |
| 422 | `invalid_reference`, `invalid_value` | A referenced id is not in this business; the database refused a value (e.g. a NUL character) |
| 422 | `payment_mismatch`, `payment_required`, `store_required`, … | Specific business rules |
| 429 | `rate_limited` | Too many requests; `details.retry_after_seconds` |
| 500 | `internal_error` | A bug. Details are logged with the request id, never returned. |
| 503 | `service_unavailable`, `licensing_unreachable`, … | Licensing is not configured or its server is unreachable. (AI provider problems come back as a safe assistant message, not an HTTP error.) |

## Health and metrics

| Route | Meaning |
|---|---|
| `GET /health/live` | The process is up. |
| `GET /health/ready` | Database reachable (503 if not); also reports Redis, deployment mode and version. |
| `GET /metrics` | Prometheus metrics; needs `Authorization: Bearer $METRICS_TOKEN` when that is set. Not routed by the cloud proxy. |

## Example: a bill

```bash
curl -s https://app.example.in/api/v1/sales \
  -H "Authorization: Bearer $TOKEN" -H "X-Store-Id: $STORE" -H "Content-Type: application/json" \
  -d '{"client_txn_id": "7f6a2d1e-0c6b-4a39-9d43-2b1f7f0b3c11",
       "lines": [{"product_id": "'$PRODUCT'", "qty": "2"}],
       "payments": [{"method": "upi", "amount": "198.00"}]}'
```

The price comes from the product unless the line gives `unit_price`; GST is computed from the business's tax
configuration; the total is rounded to the rupee by default and payments must add up to it exactly. The response
includes the bill number, totals, tax breakdown, `replayed` (true when the `client_txn_id` was already recorded)
and `warnings` (for example, stock going negative).
