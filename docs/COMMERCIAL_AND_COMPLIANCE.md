# Plans, licences, platform admin and the Compliance Centre

Code: `services/api/app/commercial/` (plans, subscriptions, entitlements, licensing), `app/compliance/`,
`app/platform/` (admin API, support). Tests: `tests/test_commercial.py`, `tests/test_compliance.py`,
`tests/test_platform.py`, and `tests/test_sync.py::test_09` for replication to local servers.

## Principle: commercial state never stops a shop from billing

Everything a business needs to keep trading always works, whatever the plan or licence state: billing, payments,
returns, stock, purchasing, customers, reports and data export. Entitlements only gate two things:

* **Growth**: adding branches, team members, POS registers, products or document storage beyond the limit.
* **Premium features**: forecasting runs, recommendation generation (`advanced_analytics`), the AI assistant, AI
  document extraction (CSV/Excel import always works), and local-server sync (`edge_server`).

`monthly_transactions` is a soft limit. Going over it shows a warning and never blocks a sale.

## Entitlement sources (`app/commercial/entitlements.py`)

| `COMMERCIAL_MODEL` | Source | Lapsed means |
|---|---|---|
| `subscription` (SaaS) | The business's `subscriptions` row: plan snapshot + add-ons + per-business overrides | The trial ended, or the period ended more than `SUBSCRIPTION_GRACE_DAYS` ago. The business becomes "restricted": growth and premium pause. |
| `licence` (self-hosted) | The installation's signed licence token, verified offline | No token, an invalid token, an expired licence term, or no refresh within the offline grace period. The installation becomes "restricted" in the same way. |

* **Plans** are data the platform admin manages (`/admin/plans`); there are no plan constants in code. A subscription
  stores a *snapshot* of its plan. Plan edits bump the plan's version and reach existing subscribers only with
  `apply_to_subscribers` (grandfathering is the default). The snapshot also lets a local server enforce the same plan
  offline: `subscriptions` replicates as a central table.
* A business without a subscription gets the `UNSUBSCRIBED_ACCESS` setting: `full` for development, or before plans
  are set up; `restricted` for production SaaS. When the platform has a default plan, new businesses start a trial on
  it.
* **Payments are not integrated.** The admin records a payment reference and extends the period. State changes are
  derived from dates (`trialing`, `active`, `past_due` within the grace period, `lapsed`); no job mutates them.
* Every change is kept in the append-only `subscription_events` table and recorded in the audit log.

## One-time licences (`app/commercial/licensing.py`)

* **Keys**: Ed25519. The licensing server holds `LICENCE_PRIVATE_KEY`; installations hold only `LICENCE_PUBLIC_KEY`.
  Generate a pair with `uv run python -m app.commercial.licensing keygen`.
* **Issuing**: `POST /admin/licences` takes its edition limits and features from a plan *at issue time*. Later plan
  edits never change what a licence holder bought. The licence key (`DIQ-XXXXX-…`, about 100 bits) is shown once.
  Only its SHA-256 hash is stored.
* **Activation**: an installation sends the key and its installation id to `POST /licensing/activate`.
  `max_installations` is enforced. The response is a signed token (EdDSA JWT) bound to that installation id
  (`aud`). For sites that never go online, the admin issues a token with
  `POST /admin/licences/{id}/offline-token`, and the owner pastes it into `POST /licence/install-token`.
* **Offline verification** happens on every check, against the signature, issuer and installation id. Time windows:
  `valid` until `refresh_after` (the refresh interval, 30 days by default), then `refresh_due` until `grace_until`
  (the offline grace period, configurable per licence). After that the state is `grace_expired`. A daily worker job
  refreshes the token when it is due. A failed refresh only records the error, and the installation keeps working
  until the grace period ends.
* **Suspension or revocation** takes effect when the installation next tries to refresh. The token it already holds
  stays valid until the grace period ends. This is deliberate: an internet outage and a suspension look the same
  to an offline shop, and neither should stop billing mid-day.
* **Update entitlement**: a release is included when its `released_on` is on or before `maintenance_until`
  (`POST /licensing/releases/latest`).
* A one-time licence includes no cloud AI, cloud hosting, backups or external API usage. Those are separate paid
  services: add-ons on a subscription, or features on the licence.
* The public `/licensing/*` endpoints are rate-limited per IP (`LICENSING_RATE_LIMIT_PER_HOUR`), and every
  activation, deactivation and token issue is audited.

## Platform admin (`/admin/*`, `users.platform_role`)

* Roles: `super_admin` (everything) and `support` (read access, support tickets, compliance verification). Grant a
  role with `uv run python -m app.platform.cli grant you@company.in super_admin`.
* Covers: overview (businesses, subscription states, estimated MRR from list prices, licences, AI usage this month,
  local-server health, app versions, support queue), system health (DB, Redis and queue length, sync backlog, AI
  errors, configuration), businesses (search, detail, suspend/reactivate), usage per month, connected local servers,
  plans, subscriptions and add-ons, licences and activations, releases, regulatory data, the compliance checklist
  catalogue, compliance verification, support requests and the platform audit log.
* **Privacy**: admin views show aggregates (counts, usage, plan state, node health). They do not expose a business's
  bills, customers or stock. Admin requests run with an explicit RLS bypass, and every admin write is audited.

## Compliance Centre (`/compliance/*`)

DukaanIQ is not a legal authority. The centre is a configurable checklist with official links and verification dates,
plus the business's own records and reminders.

* **FSSAI, per premises**: optional. A food business can bill without it, and sees guidance and a "missing"
  reminder.
  * Statuses: recorded, pending, not_provided, needs_verification, deemed_category (with the business's own
    stated basis), not_applicable.
  * The number must have 14 digits. A licence number that doesn't start with 1, or a registration number that
    doesn't start with 2, produces a warning, not a block.
  * A recorded number prints on bills (text, JSON and PDF receipts) unless `print_on_bills` is off.
  * Whether a business counts as a food business defaults by type (QSR, restaurant and kirana are food; retail is
    not). The business can change this, and the UI shows who set it.
* **Self-declared vs verified**: everything a business enters is `self_declared`. Platform staff can mark a record
  `verified` after checking it, for example on FoSCoS. Any later edit by the business resets it to `self_declared`.
* **Checklist**: the platform catalogue plus the business's own items. Items carry a jurisdiction (national or a
  state code), applicable business types and food-only flags. A "not applicable" status requires the business's
  own note. Turnover is never used to draw a conclusion.
* **Reminders** (`compliance_alerts`) are refreshed daily and on every change:
  * expiring within the business's reminder window (60 days by default);
  * expired;
  * missing, pending or needs-verification FSSAI records.

  Each reminder has a stable dedupe key, can be acknowledged, and resolves itself when the condition clears.
* **Regulatory figures** are versioned rows (`regulatory_parameters`) with a source URL, verification date and rule
  version. A new version closes the previous one. They are shown as reference material, never used for decisions.

### Seeded reference data (verified 2026-12-04)

| Item | Source |
|---|---|
| FSSAI tiers from 1 April 2026: registration up to Rs 1.5 crore turnover, State licence up to Rs 50 crore, Central above that (the kind of business also matters) | [FSSAI order dated 13 March 2026](https://www.fssai.gov.in/upload/advisories/2026/03/69b4054bb6cd6Order%20dated%2013thMarch2026_Revised%20Turnover%20threshold.pdf) |
| Perpetual validity of registrations/licences (subject to risk-based inspections). Implementation details still to confirm, so existing expiry dates are still tracked | [FSSAI press release, 13 March 2026](https://fssai.gov.in/docs/latest/press/Press%20Release_FSSAI%20Reforms_130326.pdf) |
| 14-digit number on cash receipts, invoices and bills; licence numbers start with 1, registration numbers with 2 | [FSSAI order](https://fssai.gov.in/upload/advisories/2021/10/6156936ac80bbOrder_License_Number_Print_01_10_2021.pdf), [FoSCoS FAQ](https://foscos.fssai.gov.in/faqs-license-registration?faqType=LR) |
| Packaged-commodity registration (Legal Metrology) | [Department of Consumer Affairs](https://consumeraffairs.nic.in/organisation-and-units/division/legal-metrology/registration-certificates-of-packaged-commodities) |
| EPFO / ESIC portals | [epfindia.gov.in](https://www.epfindia.gov.in), [esic.gov.in](https://esic.gov.in) |

The GST portal and Udyam links are included **without** a verification date because they were not re-checked. The
Shops & Establishments, trade licence and fire NOC items have no links, because these are state or municipal matters.
Admins can add official links per state with `PUT /admin/compliance-catalogue` (with jurisdiction set to the state
code).

## Limitations

* No payment gateway, invoices or automatic renewals for subscriptions. The admin records payments.
* Checklist items the platform adds after a local server's schema version reach it only with the next release
  migration. The business's own items and records replicate normally.
* Reminders are in-app only (no SMS, WhatsApp or email delivery).
* FSSAI numbers are checked for format only. Nothing queries FoSCoS automatically, because no official API is
  integrated. Verification is a manual step by platform staff.
