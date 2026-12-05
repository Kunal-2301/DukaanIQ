# DukaanIQ: product requirements

**Run Smarter. Sell Better. Earn More.** A business operating system for small businesses in India: billing,
stock, purchasing and accounts, plus analytics, forecasts and recommendations built on the business's own data.
This page summarises what the product is for and what it must do; the full specification is `PROMPT.md`. Status per
requirement is tracked in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## Who it is for

| Business | Typical needs |
|---|---|
| Quick-service outlets (burgers, momos, chaat, tea) | Fast counter billing, recipes that consume ingredients, delivery-platform share, daily ingredient purchasing, wastage |
| Kirana and grocery stores | Thousands of SKUs, loose items by weight, batches and expiry, credit (udhaar) customers, MRP, many small suppliers |
| Restaurants and cafes | Tables, KOTs to the kitchen, dine-in/takeaway/delivery, menu engineering, staff and rent as large fixed costs |
| Clothing and general retail | Size/colour variants, barcodes, seasonal and festive peaks, slow-moving stock, returns and exchanges |

**People**: the owner (decides, often on a phone, often in Hindi or Hinglish), store managers, cashiers, inventory
and purchasing staff, an accountant, and multi-branch owners who need one view across stores.

## The questions it answers

Every morning an owner should be able to see: yesterday's sales and **actual profit**; which products earn the most
and which sell without earning; what to buy today and what not to buy; what is running out; what sells together;
which offers would raise profit; which days will be slow; how festivals and local events will move demand; next
week's expected sales; which supplier is really cheaper; whether stock is becoming inefficient; and what to change.

The goal is **profitability, not revenue**: Understand (accurate financial and operational figures), Predict
(sales, demand, stock needs, risks), Optimise (explainable, actionable recommendations).

## Product principles

1. **Honest numbers.** No hardcoded dashboard data, no fake AI, no invented integrations. Estimates are labelled as
   estimates, with their uncertainty; synthetic data is labelled synthetic.
2. **Billing never stops.** Not for a plan limit, a missing licence, a compliance gap or an internet outage.
3. **The owner decides.** AI and analytics suggest; prices, orders and promotions change only on approval.
4. **The business's data stays the business's.** Strict tenant isolation, exportable data, audited access.
5. **Built for Indian shops.** GST (regular, composition, unregistered), rupee rounding, UPI, credit customers,
   FSSAI, festivals and wedding seasons, Hindi and Hinglish, unreliable internet, low-cost hardware.

## Functional scope

| Area | Requirements |
|---|---|
| Onboarding | Register, create a business with its type, stores and GST status; vertical defaults (categories, modules) |
| Users and roles | Role templates and custom roles, per-role limits (discount, adjustment value), store restrictions |
| Catalogue | Products, categories, units and conversions, barcodes, variants, MRP and price history, GST rate and HSN |
| Inventory | Append-only stock ledger, weighted-average cost, batches and expiry, adjustments, wastage, counts, transfers |
| Recipes | Bills of materials with wastage, costing and contribution, automatic ingredient consumption on sale |
| Purchasing | Suppliers, price observations and comparison, requisitions, purchase orders with approval, goods receipt, invoices, returns, supplier payments |
| POS and billing | Fast idempotent billing, split payments, discounts within limits, GST invoices/bills of supply/cash memos, credit sales, voids, returns and credit notes, cash registers, receipts (58/80 mm, A4) |
| Restaurant | Tables, orders, KOTs, item cancellation, billing with recipe consumption |
| Customers | Profiles with consent, credit balances, loyalty, export and anonymisation |
| Expenses | Fixed and variable expenses, voids |
| Analytics | P&L over any period, comparisons, product and category margins, sales patterns, inventory, customers |
| Reports | CSV, Excel and PDF exports of sales, products, profitability, inventory, purchases, expenses |
| Intelligence | Data quality, demand forecasts with backtests and intervals, basket analysis, replenishment, pricing what-ifs, offers, risk detection, a recommendation lifecycle with approval |
| AI assistant | Answers about the business's own records through permission-checked tools, in English, Hindi and Hinglish; proposes actions for approval |
| Document intake | Supplier invoices and price lists from PDF, images, CSV, Excel; extraction, matching, validation, human review |
| Hybrid operation | A local server per shop that bills offline and synchronises with the cloud, exactly once |
| Commercial | Subscription plans and one-time licences; entitlements that never block billing; platform admin and support |
| Compliance | GST configuration with sourced rates, FSSAI per store printed on bills, a compliance checklist with reminders |

## Non-functional requirements

* **Speed**: saving a bill well under a second at the counter (measured: p95 27 ms on a laptop, see
  [PERFORMANCE.md](PERFORMANCE.md)).
* **Reliability**: no lost or duplicated bills across retries, crashes and disconnections; backups with a tested
  restore.
* **Security**: see [SECURITY.md](SECURITY.md). **Observability**: metrics, logs, alerts, optional tracing.
* **Accessibility and language**: usable on low-cost Android phones and tablets; English and Hindi interface.
* **Deployability**: one-VM cloud deployment and a packaged local server, documented in
  [DEPLOYMENT.md](DEPLOYMENT.md).

## Business model

Subscription SaaS (plans with growth limits and premium features) or a one-time licence for self-hosted
installations, with optional paid services (cloud AI, hosting, backups). Details:
[COMMERCIAL_AND_COMPLIANCE.md](COMMERCIAL_AND_COMPLIANCE.md).

## Out of scope for the first release

Payment gateway for subscriptions; e-invoicing, e-way bills and GST return filing; SMS/WhatsApp/email delivery;
weather data; payroll; accounting ledgers beyond the P&L (use exports with the business's accountant); marketplace
or delivery-platform integrations.

## First-release acceptance

From `PROMPT.md` §30. Current state: every operational, multi-industry, hybrid, intelligence, GenAI and production
requirement is implemented and tested in the backend, and the web app (owner dashboard and back office, the
installable POS with its own offline queue, platform admin, English and Hindi) is built and covered by unit and
browser tests, except where [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) says otherwise. How to use it:
[USER_GUIDE.md](USER_GUIDE.md).
