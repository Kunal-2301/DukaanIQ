# Compliance

DukaanIQ helps a business keep correct records and remember its obligations. It is not a legal or tax authority and
does not file anything on the business's behalf. Regulatory figures are data with a source and a verification date,
never constants in code, so they can be corrected without a release.

## GST

Code: `app/tax/`. Configured per business (`GET/PUT /api/v1/tax/config`), with every change kept in
`tax_configuration_history`.

| Setting | Effect on bills |
|---|---|
| `regular` (GSTIN required) | Tax invoice. CGST + SGST within the state, IGST for another place of supply. Prices can include or exclude tax. |
| `composition` (GSTIN and category required) | Bill of supply: no tax shown or collected on the bill. |
| `unregistered` | Cash memo without GST. |
| `unknown` | Treated like unregistered until set, with a warning. |

* **Rates are reference data**: slabs (`GST_0`, `GST_3`, `GST_5`, `GST_12`, `GST_18`, `GST_28`, `GST_40`, `EXEMPT`)
  are rows with an effective-from date, source and verification fields; a sale uses the rate effective on its date.
  A business can add its own rates. The seeded slabs were checked against secondary sources on 2026-12-03; their
  `verified_on` stays empty until someone checks them against the official CBIC notification text.
* Each product carries its HSN/SAC code and rate code. Choosing the right rate for an item is the business's
  responsibility; the demo data's rates are illustrative.
* Bills store the taxable value and each tax component per line; returns produce credit notes that reverse them.
* Totals can be rounded to the rupee (`round_off_bills`); the round-off is stored separately.
* Reports (sales, purchases, P&L) separate GST collected from revenue and can be exported for an accountant (CSV,
  Excel, PDF).

**Not implemented**: e-invoicing (IRN/QR), e-way bills, GSTR return files, TDS/TCS, input tax credit
reconciliation. Use the exports with the business's accountant or GST software.

## Food safety (FSSAI)

Optional per store: billing never depends on it. A recorded 14-digit FSSAI number prints on receipts. The
Compliance Centre (`/api/v1/compliance/*`) tracks status, expiry and reminders, with official links and their
verification dates. Details, the seeded reference data and its sources:
[COMMERCIAL_AND_COMPLIANCE.md](COMMERCIAL_AND_COMPLIANCE.md#compliance-centre-compliance).

## Other obligations

The checklist also covers items such as Legal Metrology registration for packaged goods, EPFO/ESIC, Udyam, Shops &
Establishments, trade licence and fire NOC. State and municipal items have no links unless an admin adds an official
one for that state. A business marks an item "not applicable" only with its own note; turnover is never used to
decide applicability for it.

## Records and integrity

* Bills, payments, returns, purchases and stock movements cannot be edited or deleted: corrections are voids,
  returns, credit notes or adjustments, each with a reason, user and time ([DATABASE.md](DATABASE.md)).
* Bill numbers come from per-store sequences under a lock; offline bills keep the number printed on the device.
* Sensitive actions are in an append-only audit log ([SECURITY.md](SECURITY.md#audit-and-integrity)).
* Full card numbers are refused in payment references.

## Personal data (Digital Personal Data Protection Act, 2023)

* Customer data is entered by the shop for its own customers: name, phone, optional email and GSTIN, purchase
  history, credit (udhaar) balance and loyalty points.
* **Consent**: a per-customer marketing-consent flag. The app does not send marketing messages itself.
* **Access and erasure**: `GET /api/v1/customers/{id}/export` returns everything held about a customer;
  `POST /api/v1/customers/{id}/anonymise` removes their identity while keeping the business's accounting records.
  Both are audited.
* Each business's data is isolated in the database ([SECURITY.md](SECURITY.md#tenant-isolation)). Platform staff
  see aggregates, and their actions are audited.
* The AI assistant sends tool results, which can include business data, to the configured model provider. Choose
  the provider (or `LLM_PROVIDER=none`) with that in mind ([AI_INTEGRATION.md](AI_INTEGRATION.md)).

This is a description of features, not legal advice: a business remains responsible for its own notices, consents
and retention decisions.
