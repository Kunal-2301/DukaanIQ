# DukaanIQ — Implementation Status

Legend: ✅ implemented + tested · 🟡 partial (see notes) · ⬜ not started. "Tested" means an automated test exercises it.

## Phase 1 — Foundation ✅
- ✅ Monorepo layout, Docker Compose (Postgres 17, Redis 7), `.env.example`
- ✅ FastAPI app factory, config, structured logging, Prometheus `/metrics`, `/health/live|ready`
- ✅ Auth: register/login/refresh (rotating)/logout (session revocation), Argon2id, lockout, rate limiting
- ✅ Multi-tenancy: org/store context validated from membership; **Postgres RLS on every tenant table** (app role is
  non-superuser), RLS coverage test, cross-tenant tests
- ✅ RBAC: 9 roles from templates, custom roles, per-role limits (discount %, adjustment value), store restrictions
- ✅ Onboarding with vertical profiles (qsr/kirana/restaurant/retail) and module toggles
- ✅ Append-only audit log (DB trigger)

## Phase 2/3 — Operations + verticals ✅ (backend)
- ✅ Products, categories, units + conversions (kg↔g, packs), barcodes (internal EAN-13), price history
- ✅ Variants (size × colour) with SKUs/barcodes (retail)
- ✅ Inventory ledger (append-only), WAC valuation, row-locked stock levels, FEFO batches/expiry, adjustments,
  wastage, stock counts, transfers, dead stock, expiring, ledger↔cache reconciliation
- ✅ Recipes/BOM with versions, prep wastage %, unit conversion, costing & contribution, auto-consumption on sale
- ✅ Suppliers, catalogue, provenance-tracked price observations, comparison, price-increase detection, balances,
  payments, performance (lead time / fill rate)
- ✅ Procurement: requisitions, PO + approval, GRN (over-receipt + price-variance validation), invoices (duplicate +
  total validation, one-step receive), purchase returns
- ✅ POS/billing: idempotent sales, discounts with role limits, GST engine (CGST/SGST/IGST, inclusive/exclusive,
  composition bill of supply, unregistered cash memo), round-off, split payments, UPI "recorded" vs verified,
  card-number guard, credit (udhaar), loyalty, voids, returns/credit notes, registers (open/close/variance/pay-outs)
- ✅ Receipts: JSON (browser print), 58/80mm text, A4 PDF
- ✅ Restaurant: tables, orders, KOTs with status flow, item cancel, billing → sale + recipe consumption
- ✅ Customers: profiles, consent, export, anonymisation (erasure)
- ✅ Expenses with fixed/variable behaviour; voids instead of deletes
- 🟡 Promotions: CRUD, owner activation, observed performance. Not auto-applied at POS (cashier applies discount with
  promotion id).
- ✅ GST rate slabs seeded as reference data with provenance; ⚠ `verified_on` NULL until checked against the official
  CBIC notification text (secondary sources reviewed 2026-12-03)

## Phase 4 — Financial analytics ✅ (backend)
- ✅ P&L over any date range / Indian FY in org timezone: gross sales, discounts, returns, net sales (excl. GST),
  GST collected, round-off (separate), COGS (WAC), gross profit, wastage, variable vs fixed expenses (periodic expenses
  spread by day; input GST excluded for regular taxpayers), contribution margin, net operating profit + disclosures
- ✅ Previous-period comparison, overview (today / same day last week / WoW / MoM; profit fields hidden without
  `reports.financial`)
- ✅ Sales series (hour/day/week/month), weekday × hour pattern, payment mix (UPI "recorded" flagged), discount
  analysis (by cashier/product), returns & voids
- ✅ Product/category margins, profit share, loss-making / low-margin flags, missing-cost flag
- ✅ Inventory analytics (valuation, low/out/negative, expiring value, wastage, count discrepancy, turnover)
- ✅ Customer analytics (capture rate, repeat rate, top customers, monthly new vs returning)
- ✅ Reports export CSV (formula-injection safe, UTF-8 BOM) / Excel / PDF: sales daily/weekly/monthly, products,
  categories, profitability, inventory, wastage, purchases, supplier comparison, expenses; exports audited
- ✅ Tests validate every figure against a hand-calculated scenario (`tests/test_analytics.py`)
- ⬜ Forecast + recommendation-impact reports (Phase 5)
## Phase 5 — Intelligence engine ✅ (backend)
- ✅ Data quality layer: duplicate bills, missing costs, missing opening stock, negative stock, ledger reconciliation,
  invalid units, timestamp anomalies, unexplained no-sales days, invoice/GRN mismatch, unusual values; score + events
- ✅ Forecasting (`app/intelligence/forecasting.py`, pure pandas): 6 baselines (historical mean, seasonal naive,
  MA7/MA28, weekday mean, Holt-Winters weekly) + global ML (CatBoost / LightGBM / sklearn HistGB) with a gap-based
  direct strategy (h7, h30) that makes leakage structurally impossible; rolling-origin backtests; WAPE/MAE/RMSE/bias;
  selection by backtest; empirical 80% intervals; stockout days treated as censored demand; confidence + sufficiency
- ✅ Event calendar features (wedding season, festivals...) tested by ablation per shop (kept only if they improve
  backtest WAPE) + descriptive association with CI, labelled "association, not causation"
- ✅ Cold start: owner estimates blended with early actuals (weight grows to 100% at 14 days)
- ✅ Product, revenue, bills, category, hourly (profile) and ingredient (recipe-exploded) forecasts
- ✅ Model registry (versioned, active/retired, artifacts via joblib, optional MLflow logging), evaluations stored
- ✅ Basket analysis (Apriori up to 3 items: support/confidence/lift/frequency/basket value/combined margin)
- ✅ Replenishment: lead time + review period demand, safety stock (service level), on hand, open POs, MOQ/pack
  rounding, shelf-life and max-stock caps, budget allocation by urgency, per-item written explanation
- ✅ Pricing what-if: GST-aware net price, recipe/WAC cost, elasticity estimated only with real price variation
  (log-log + weekday controls, |t|≥2), otherwise labelled assumption scenarios + break-even volume change
- ✅ Offers: combos from basket rules with cannibalisation + break-even uplift (only suggested when plausible),
  expiry clearance (forecast vs remaining batch), dead stock, happy hours (food businesses, 8+ weeks)
- ✅ Risk detection: declining revenue, margin reduction, unexpected sales vs forecast interval, cost increases,
  unusual expenses, repeated count discrepancies, excessive wastage, slow-moving stock, frequent stockouts, supplier
  delays
- ✅ Recommendations: lifecycle (new/viewed/accepted/rejected/snoozed/applied/expired/resolved), feedback, dedupe by
  fingerprint, 30-day reject cooldown, max 7 new alerts per run, explicit approval → *draft* PO / price change (with
  `prices.manage`) / *draft* promotion; before/after outcome measurement for price changes; Action Centre API
- ✅ Celery worker (`app.worker`) with nightly beat schedule; API can run jobs inline (`wait` / `JOBS_INLINE`)
- ✅ Tests: engine mechanics on labelled synthetic data (leakage, metrics, selection, ablation keep/drop, Apriori,
  elasticity) + API end-to-end
- 🟡 Promotion performance is observational only (no uplift modelling / controlled experiments yet)
- 🟡 Weather/temperature features not implemented (no verified provider configured)
## Phase 6 — GenAI ⬜
## Phase 7 — Hybrid edge/cloud sync 🟡 (tables only: outbox/inbox/cursors/conflicts/edge_nodes)
## Phase 8 — Commercial & compliance 🟡 (GST config done; FSSAI/compliance centre/licensing/subscriptions pending)
## Phase 9 — Hardening ⬜
## Frontend ⬜

## Known limitations / decisions
- Stock is per store (no bin/location table). COGS uses moving WAC even for batch-tracked items.
- Negative stock is allowed (billing must never block) and surfaced as a warning + data-quality signal.
- Stock count variance is measured at posting time.
- Restaurant inventory is consumed at billing, not at KOT time; cancelled-after-prep items should be logged as wastage.
- Product-level analytics attribute returns to the original sale; the P&L attributes returns to the return date.
- Inventory turnover uses current stock value as a proxy for average inventory.
- PDF reports use built-in Helvetica: Devanagari product names do not render in PDF yet (CSV/Excel are fine).
- LightGBM needs `brew install libomp` on macOS (works in the Linux Docker image).
