# Security

What protects a business's data in DukaanIQ, how it is tested, and what an operator must configure. Tests referred
to are in `services/api/tests/` (`test_security.py`, `test_tenancy.py`, `test_identity.py` and others).

## Accounts and sessions

* Passwords are hashed with **Argon2id** (`argon2-cffi` defaults). Minimum length 8.
* **Lockout**: 5 wrong passwords lock the account for 15 minutes. Login and registration are also rate-limited per
  client IP (`LOGIN_RATE_LIMIT_PER_MINUTE`, counters in Redis).
* **No account enumeration**: an unknown email gets the same answer as a wrong password, after the same Argon2 work
  (a dummy hash is checked), so timing does not reveal which emails exist.
* **Tokens**: short-lived access tokens (HS256 JWT, `ACCESS_TOKEN_MINUTES`) tied to a server-side session that is
  checked on every request, so logout and revocation are immediate. Refresh tokens rotate on use and are stored
  hashed. Forged, unsigned, expired and wrong-type tokens are rejected (tested).
* `JWT_SECRET` must be 32+ random characters; production refuses to start with a weak or default secret.

## Access control

* **Roles and permissions** per business (templates plus custom roles), with limits such as the largest discount
  or stock adjustment value a role may approve. Permissions are enforced in the backend on every route and inside
  services; the UI only hides what a user cannot do. The permission each route needs is listed in
  [API_REFERENCE.md](API_REFERENCE.md).
* **Store restrictions**: a member can be limited to some stores; `X-Store-Id` is checked against them.
* **Platform staff** (`super_admin`, `support`) use separate `/admin` routes; their cross-business reads are
  aggregate where possible, and every write is audited. Roles are granted only from the server CLI
  (`python -m app.platform.cli grant <email> super_admin`).
* **AI** cannot exceed the user's rights: it calls the same permission-checked services, and only proposes actions
  that a person approves ([AI_INTEGRATION.md](AI_INTEGRATION.md)).

## Tenant isolation

Defence in depth, so that one bug does not expose another business's data:

1. `X-Org-Id` / `X-Store-Id` are validated against the user's membership, never trusted.
2. Services filter by the current business.
3. **PostgreSQL row-level security** on every business table, forced, for an app role without `BYPASSRLS`. The
   business id is set per transaction by the server. `test_rls_coverage` fails if a business table lacks RLS.
4. **Same-business foreign keys**: a database trigger refuses any reference from one business's row to another's,
   whatever code path wrote it.

Tested by a generated sweep: every route that takes an id is called by business B with business A's ids in paths and
bodies (~3,000 requests). It checks that nothing leaks, no write is accepted, nothing answers 500, A's rows and data
are unchanged, and no cross-business reference exists afterwards. The detector itself was validated by running the
sweep with A's own credentials (it then reports leaks, as it should).

## Input handling

* Every request body is validated by a typed schema; money is `Decimal`, never float.
* Search and sort parameters are bound or whitelisted (injection tests for SQL metacharacters in `q` and `sort`).
* Body size limits: JSON `MAX_REQUEST_MB` (4 MiB), uploads `MAX_UPLOAD_MB`, sync pushes `SYNC_MAX_PUSH_MB`. Oversized
  requests get 413 before the body is read.
* Values the database refuses (for example NUL characters) give 422, not 500.
* **Uploads**: type checked by magic bytes (not the extension or the client's content type), SVG/HTML refused,
  server-generated storage keys (no path traversal), originals stored write-once, downloads served as attachments.
* **Exports**: CSV cells that start with formula characters are neutralised (spreadsheet formula injection).
* **Payments**: full card numbers are refused in payment references (long digit runs that look like a card number).

## Transport and HTTP

* Cloud: Caddy terminates TLS with automatic certificates, redirects HTTP to HTTPS and adds HSTS,
  `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy` and `Permissions-Policy`; `/metrics` is not
  routed publicly. The API adds `nosniff`, `DENY` and `no-referrer` itself (local servers have no proxy).
* CORS allows only `CORS_ORIGINS`; no cookies are used (bearer tokens), so there is no CSRF surface.
* **Client IPs**: uvicorn trusts `X-Forwarded-For` only from `FORWARDED_ALLOW_IPS` (default `127.0.0.1`). The cloud
  compose trusts its Caddy container, and Caddy does not pass on a client's own `X-Forwarded-For`, so per-IP rate
  limits cannot be dodged by sending a fake header (checked live: spoofed logins still hit 429).
* `/metrics` requires `METRICS_TOKEN` when it is set.

## Secrets

* Secrets live in environment files that are never committed (`.env`, `infrastructure/cloud/.env` and `app.env`,
  `infrastructure/edge/.env`; `.gitignore` allows only `*.example` files).
* Runtime containers get the app database role only; the admin URL is given to the one-shot `migrate` and `ops`
  containers.
* Platform API keys are exported from `.env` only by credential-shaped name, never over a variable already set, and
  never when `ENVIRONMENT=test`. The application never logs them.
* Local server nodes authenticate with a secret shown once and stored hashed; licence keys likewise. The licence
  signing key (`LICENCE_PRIVATE_KEY`) exists only on the licensing server.

## Audit and integrity

* Append-only audit log (database trigger) for sensitive actions: logins, role and member changes, price changes,
  voids and returns, stock adjustments, exports, approvals, platform staff actions, AI actions that are not
  read-only, sync node changes.
* Financial and stock records are append-only or corrected by reversal ([DATABASE.md](DATABASE.md)).

## Personal data

Customer records hold only what the shop enters (name, phone, optional email, GSTIN), with a marketing-consent flag.
A customer's data can be exported (`GET /customers/{id}/export`) or anonymised (`POST /customers/{id}/anonymise`);
anonymisation keeps the sales history for the accounts while removing the identity. See
[COMPLIANCE.md](COMPLIANCE.md).

## Production checklist

- [ ] `ENVIRONMENT=production`, strong unique `JWT_SECRET`, `REDIS_PASSWORD`, database passwords.
- [ ] `DATABASE_URL` uses the app role; `DATABASE_ADMIN_URL` only for migrate/ops.
- [ ] `CORS_ORIGINS` set to the real web origin(s).
- [ ] `METRICS_TOKEN` set; Prometheus and Grafana reachable only through an SSH tunnel or VPN; Grafana admin password
      changed.
- [ ] `UNSUBSCRIBED_ACCESS=restricted` for a public SaaS.
- [ ] Backups copied off the machine and a restore drill run ([DEPLOYMENT.md](DEPLOYMENT.md#backups-and-recovery)).
- [ ] On local servers: LAN-only binding where possible, a backup disk, and the cloud URL over HTTPS.

## Known gaps

* No multi-factor authentication yet.
* Backups are not encrypted by the scripts; store them on encrypted media or encrypt them before copying off site.
* No external penetration test has been done; the security tests are the project's own.
* No web application firewall; rate limits cover login, registration, licensing and AI chat, not every route.
