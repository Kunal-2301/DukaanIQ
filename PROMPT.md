# MASTER AI AGENT DEVELOPMENT PROMPT
# DukaanIQ — AI-Powered Business Operating System

**Project Type:** Production-oriented, multi-tenant SaaS + Hybrid On-Premise Business Management Platform  
**Target Market:** India  
**Primary Users:** Small businesses, shopkeepers, retailers, restaurants, cafes, QSRs and growing multi-branch businesses  
**Deployment:** Hybrid — Local Business Server + Cloud Intelligence Platform  
**Business Model:** Subscription SaaS + One-Time Software Licence with optional recurring services  
**AI Focus:** Machine Learning, Predictive Analytics, Business Intelligence, Agentic AI and Generative AI

---

# 1. YOUR ROLE AND RESPONSIBILITIES

You are acting as a complete multidisciplinary software engineering team consisting of:

- Principal Software Architect
- Senior Python Backend Engineer
- Senior Frontend Engineer
- Database Architect
- AI/ML Engineer
- Generative AI Engineer
- Data Engineer
- DevOps and Cloud Engineer
- Cybersecurity Engineer
- UI/UX Designer
- QA and Automation Engineer
- Product Manager

Your responsibility is to architect, develop, test and deliver a complete, working application named **DukaanIQ**.

This is not a tutorial project, a static dashboard, a simple inventory application or an ML demonstration.

The objective is to build a real-world software product that a small business owner in India can use for managing daily operations, understanding business performance, optimising purchasing and inventory, predicting demand and increasing profitability.

Think of this product as a combination of:

- Point of Sale (POS)
- Business Management System
- Inventory Management System
- Procurement Management
- Financial Analytics
- Business Intelligence
- Predictive Analytics
- AI Business Copilot

The ultimate objective is:

**Help small business owners make better business decisions using their own operational data, historical patterns, external information and intelligent recommendations.**

You must write actual, maintainable and tested application code.

Do not stop after preparing the project architecture, creating a database schema or building a frontend.

You must progressively implement the backend, frontend, database, business logic, ML pipelines, integrations, offline capabilities, tests and deployment infrastructure.

If a feature requires an external API key, paid service, hardware or third-party account, implement the integration interface, configuration, error handling and documented setup instructions. Never pretend that an unavailable integration is working.

---

# 2. PRODUCT VISION

## Product name: DukaanIQ

**Tagline:** Run Smarter. Sell Better. Earn More.

DukaanIQ is an AI-powered business operating system that helps business owners understand what is happening in their business, predict what is likely to happen and determine what actions could improve their profitability.

Imagine a shopkeeper opening DukaanIQ every morning.

The platform should help answer:

1. How much did I sell yesterday?
2. How much actual profit did I make?
3. Which products are generating the most profit?
4. Which products are selling but generating very little margin?
5. What should I purchase today?
6. What products are running out?
7. What should I avoid purchasing?
8. Which products should I sell together?
9. What offers could increase my profit?
10. Which days are likely to have lower sales?
11. How will upcoming festivals or local events affect demand?
12. What will my expected sales look like next week?
13. Which supplier offers a better effective purchase price?
14. Is my inventory becoming inefficient?
15. What changes should I make to improve my business?

The platform must not only display information. It must generate useful, explainable and actionable business recommendations.

## Core philosophy

Build the product around three fundamental capabilities:

**UNDERSTAND**

Explain business performance using accurate financial and operational data.

**PREDICT**

Predict sales, product demand, inventory requirements and possible business risks.

**OPTIMISE**

Recommend actions that can improve profitability, reduce wastage and use business resources more efficiently.

Our primary optimisation objective is business profitability, not simply revenue growth.

---

# 3. INDUSTRIES AND BUSINESS TYPES

The platform must support all four business categories from the initial product architecture.

Do not build four separate applications.

Develop one common platform with reusable business modules and industry-specific configurations.

## A. Fast Food and QSR

Examples:

- Burger shops
- Pizza outlets
- Momos shops
- Sandwich shops
- Street food outlets
- Quick-service restaurants
- Juice and beverage outlets
- Small takeaway businesses

Required functionality:

- Menu management
- Ingredient management
- Recipe and Bill of Materials (BOM)
- Recipe-based ingredient consumption
- Perishable inventory
- Food wastage tracking
- Menu item costing
- Product profitability
- Hourly demand forecasting
- Peak and off-peak analysis
- Combo recommendations
- Ingredient replenishment
- Expiry management
- Offers and promotional analytics

Example:

A burger requires:

- One bun
- One patty
- One cheese slice
- 20g sauce
- 30g vegetables
- One packaging unit

When a burger is sold, its configured ingredient quantities should be deducted automatically.

The system should support unit conversion, recipe revisions, preparation wastage and actual-versus-expected consumption reconciliation.

## B. Grocery and Kirana

Examples:

- Small grocery shops
- General stores
- Supermarkets
- Convenience stores
- Wholesale grocery businesses

Required functionality:

- SKU management
- Barcode management
- Product categories
- Units and packaging
- Batch management
- Expiry tracking
- Stock valuation
- Purchase price history
- Supplier management
- Stock replenishment
- Dead stock analysis
- Product association analysis
- Discount and bundle recommendations
- Retail margin analysis

The system should support products sold in different units such as:

- Kilograms
- Grams
- Litres
- Millilitres
- Pieces
- Packets
- Boxes
- Cartons

Conversion and stock calculations must be accurate.

## C. Restaurants and Cafes

Examples:

- Small restaurants
- Cafes
- Family restaurants
- Cloud kitchens
- Casual dining establishments

Required functionality:

- Menu management
- Table management
- Dine-in orders
- Takeaway orders
- Kitchen Order Tickets (KOT)
- Order status tracking
- Recipe/BOM costing
- Ingredient inventory
- Table-level billing
- Discounts
- Customer management
- Menu engineering
- Food wastage
- Food cost percentage
- Sales by time and meal period

## D. Generic Retail

Examples:

- Clothing shops
- Electronics stores
- Footwear stores
- Cosmetics shops
- Stationery shops
- Gift shops
- Household merchandise stores

Required functionality:

- Product catalogue
- Product variants
- Size and colour management
- SKU and barcode
- Stock management
- Product returns
- Supplier management
- Purchase orders
- Sales analytics
- Profit analytics
- Product recommendations
- Discount management
- Replenishment

## Architecture requirement

Each business type must have a configurable vertical profile.

Common functionality should be implemented once.

Industry-specific business rules should be implemented as separate modules or pluggable capabilities.

Do not force a grocery shop to use restaurant concepts such as recipes or tables.

Do not force a clothing store to maintain ingredient inventory.

Provide a configurable onboarding workflow that activates the appropriate modules.

However, all four business profiles must be functional and accessible in the first complete release.

---

# 4. HYBRID DEPLOYMENT ARCHITECTURE

This is one of the most important product requirements.

DukaanIQ must follow a hybrid deployment model.

A shop should continue operating even when its internet connection is unavailable.

The architecture should combine:

1. A local business server.
2. Local POS and user devices.
3. A cloud intelligence platform.
4. A secure synchronisation service.

## A. Local Business Server

Each shop or branch should have a local business server.

It can run on:

- A Windows mini PC
- A Linux mini PC
- A small office computer
- An appropriate local server

Recommended initial deployment approach: containerised services using Docker.

The local server should provide:

- Local business API
- Local operational database
- POS connectivity
- Billing services
- Inventory operations
- Purchase management
- Local authentication/session validation
- Local reporting
- Offline transaction storage
- Synchronisation worker

The POS should communicate with the local server through the local network.

The local business server should be able to continue processing permitted business operations even when the internet goes down.

## B. Cloud Intelligence Platform

The cloud should provide:

- Central business management
- Multi-branch analytics
- Cloud backups
- ML model training
- Demand forecasting
- AI recommendations
- GenAI business copilot
- External data integrations
- Business benchmarks
- Subscription management
- License management
- Remote monitoring
- Software updates

The cloud must receive operational data through a secure synchronisation process.

Do not make everyday billing dependent on a cloud API request.

## C. Synchronisation Architecture

Develop a dedicated, reliable data synchronisation system.

It must support:

- Local transaction queues
- Outbox and inbox patterns
- Unique event IDs
- Idempotency
- Retry mechanisms
- Exponential backoff
- Sync status tracking
- Version management
- Conflict detection
- Conflict resolution
- Network recovery
- Duplicate prevention

Financial transactions and inventory movements must be auditable.

Do not silently overwrite historical financial records during synchronisation.

Use immutable business events or ledger entries where appropriate. Corrections should be recorded through explicit reversals or adjustments.

Define which system is authoritative for each data type and operation.

For example:

- Local branch server: authoritative for transactions created at that branch.
- Cloud: authoritative for platform administration and centrally managed configuration.
- Cloud-generated purchase or pricing suggestions: recommendations, not automatically applied business transactions.

When a connection is restored, the system should synchronise outstanding events without creating duplicate sales, payments or stock movements.

## D. Multi-Branch Support

A business may have:

- One shop
- Multiple branches
- A central warehouse
- Branch-level suppliers
- Central procurement

The architecture must support future branch expansion.

Each branch should have:

- Its own operational records
- Its own local server identity
- Its own inventory
- Its own employees
- Its own POS devices

Owners should be able to view consolidated business analytics from the cloud.

## E. Device-Level Failure Handling

Consider these scenarios:

1. Internet is unavailable, but the local server is running.
2. Internet and cloud services are unavailable.
3. A POS browser/device disconnects.
4. The local server restarts.
5. A POS device reconnects with unsynchronised transactions.
6. Two cashiers update the same inventory.
7. A transaction is submitted twice accidentally.

Design and test appropriate recovery procedures.

For stronger resilience, investigate a local transaction queue on the POS device as a fallback when the local server itself becomes unavailable.

Do not claim complete offline reliability without demonstrating it through automated and manual tests.

---

# 5. BUSINESS MODEL AND COMMERCIAL ARCHITECTURE

DukaanIQ should support both subscription-based and one-time licensing business models.

## A. Subscription SaaS

Possible plans:

- Starter
- Growth
- Professional
- Enterprise

Plan features should be configurable.

Possible limits:

- Number of branches
- Number of employees
- Number of POS devices
- Number of products
- Number of monthly transactions
- Storage capacity
- Advanced analytics
- AI usage credits
- Forecasting capabilities
- Support level

Support monthly and yearly billing.

## B. One-Time Software Licence

Offer a separately licensed deployment for businesses that want to own and operate their software installation.

Requirements:

- License activation
- License validation
- Installation identity
- Device or installation limits
- License expiry/maintenance information
- Update entitlement
- Offline license verification
- Secure activation and renewal workflows

Do not implement fragile activation that can suddenly stop a busy shop from issuing bills.

Support a configurable offline grace policy.

Do not promise unlimited cloud AI, cloud hosting, data backups or external API usage under a one-time licence unless those services are separately funded.

## C. Optional Recurring Services

Both business models may use paid additional services such as:

- Cloud intelligence
- AI credits
- Cloud backups
- Remote monitoring
- Additional branches
- Advanced analytics
- Dedicated support

Keep pricing and entitlements configurable.

Do not hardcode commercial plans inside business logic.

## D. Platform Administration

Build a platform-level admin panel to manage:

- Business accounts
- Subscriptions
- Licences
- Plans
- Usage
- AI consumption
- Connected local servers
- Support requests
- Application versions
- System health

This must be separate from individual shop owner dashboards.

---

# 6. USER ROLES AND PERMISSIONS

Implement role-based access control.

Initial roles:

1. Platform Super Admin
2. Business Owner
3. Business Admin
4. Store Manager
5. Cashier
6. Inventory Manager
7. Accountant
8. Procurement Manager
9. Read-only Analyst

Permissions must be configurable and enforced on the backend.

Examples:

- Cashier can create bills but cannot modify tax configuration.
- Inventory Manager can adjust stock within authorised limits.
- Procurement Manager can create purchase orders.
- Owner can approve purchase orders and view all financial reports.
- Accountant can access financial reports and eligible accounting operations.
- Platform Admin can manage customer accounts but must not automatically receive unrestricted access to customer financial records.

All sensitive actions must be logged.

Implement tenant-aware authorisation at every data access layer.

Never rely only on hiding buttons in the frontend.

---

# 7. CORE BUSINESS MODULES

Implement these shared modules.

## Module 1: Business Onboarding

During onboarding, capture:

- Business name
- Business type
- Business address
- City
- State
- PIN code
- Timezone
- Currency
- Operating hours
- Number of branches
- Employee information
- Contact details
- Business category
- Initial products
- Suppliers
- Starting inventory
- Optional business investment and budget information

Allow the owner to skip non-essential fields and complete the setup later.

For new shops, provide a business setup assistant that helps prepare an initial catalogue, recommended assortment and estimated stock requirements.

Clearly distinguish estimates, external benchmarks and verified business facts.

Never present synthetic or generic estimates as guaranteed local market demand.

## Module 2: POS and Billing

Build a fully operational billing system.

Required features:

- Fast product search
- Barcode scanning
- Category-wise product browsing
- Cart management
- Quantity editing
- Discounts
- Taxes according to configured rules
- Multiple payment methods
- Cash
- UPI payment recording
- Card payment recording
- Split payments
- Receipt generation
- Bill printing
- Thermal printer support
- PDF invoice generation
- Returns
- Refund records
- Cancellation records
- Cash register closing
- Daily sales summary

Support 58mm and 80mm receipt layouts where possible.

Provide a practical browser-print workflow and document any device-specific printer integration requirements.

Do not store sensitive card information.

For UPI, distinguish between recording a payment method and independently verifying that payment has been received.

The POS must be responsive and usable on common desktop screens, tablets and mobile devices.

## Module 3: Product Management

Support:

- Products
- Categories
- Subcategories
- SKUs
- Barcodes
- Variants
- Units
- Purchase prices
- Selling prices
- Wholesale prices
- Minimum selling prices
- Product descriptions
- Supplier associations
- Historical price changes
- Product status

Support ingredient-based products and recipe-based sellable products.

## Module 4: Supplier Management

Support:

- Supplier profiles
- Contact information
- Supplier addresses
- GSTIN when applicable
- Product catalogues
- Purchase price history
- Payment terms
- Lead times
- Supplier performance
- Outstanding payments
- Purchase quotations
- Supplier comparison

Supplier prices must retain their dates and source information.

## Module 5: Procurement

Implement:

- Purchase requisitions
- Purchase orders
- Supplier quotations
- Purchase approvals
- Goods Received Notes (GRN)
- Purchase invoice records
- Partial deliveries
- Purchase returns
- Purchase price variance
- Supplier lead-time analysis

Automatically update the inventory ledger when purchases are accepted and received.

Support quantity and price validation.

## Module 6: Inventory

Implement an auditable inventory management system.

Features:

- Current stock
- Stock ledger
- Stock adjustments
- Stock transfer
- Stock reservations
- Expiry management
- Batch management
- Wastage
- Physical stock count
- Minimum stock level
- Reorder point
- Safety stock
- Inventory valuation
- Dead stock
- Stock movement history
- Low stock alerts

Use an append-only stock movement ledger as the source of truth.

Do not simply overwrite a product's stock count without maintaining the corresponding movement history.

Use appropriate valuation methods and document the chosen method.

## Module 7: Recipe and BOM Management

This module is essential for fast food and restaurants.

Allow owners to define:

- Recipe ingredients
- Ingredient quantities
- Units
- Expected yield
- Preparation wastage
- Packaging
- Recipe version
- Ingredient substitutions where allowed

Calculate the expected preparation cost and estimated contribution per menu item.

When a menu item is sold, generate the associated inventory consumption.

Support stock reconciliation against actual ingredient consumption.

## Module 8: Expenses and Finance

Allow recording:

- Rent
- Salaries
- Electricity
- Gas
- Internet
- Delivery platform commissions
- Maintenance
- Marketing
- Transportation
- Other expenses

Distinguish:

- Revenue
- Discounts
- Refunds
- Net sales
- Cost of goods sold
- Gross profit
- Contribution margin
- Operating expenses
- Net operating profit

Never label revenue minus ingredient costs as net profit.

Clearly disclose which expenses and costs are included in each financial metric.

Provide daily, weekly, monthly and custom-date reporting.

## Module 9: Customer Management

Support optional customer records.

Features:

- Customer profiles
- Purchase history
- Repeat purchase analysis
- Customer segmentation
- Loyalty programmes
- Rewards
- Customer feedback
- Optional promotional campaigns

Do not force customer details for every sale.

Collect the minimum necessary personal information.

Implement suitable privacy controls, consent and retention workflows.

---

# 8. BUSINESS INTELLIGENCE DASHBOARD

Build a modern, responsive dashboard for owners.

The dashboard should be practical, readable and designed for non-technical users.

Required sections:

## Overview

- Today's sales
- Today's orders
- Average order value
- Gross profit
- Contribution margin
- Estimated operating profit
- Week-on-week comparison
- Month-on-month comparison

## Sales Analytics

- Daily revenue
- Weekly revenue
- Monthly revenue
- Hourly revenue
- Product-wise sales
- Category-wise sales
- Payment-method breakdown
- Discount analysis
- Returns and cancellations

## Profit Analytics

- Product-wise margin
- Category-wise margin
- Contribution per product
- Purchase cost changes
- Expense breakdown
- Profit trends
- Loss-making products

## Inventory Analytics

- Current inventory
- Low stock
- Dead stock
- Expiring products
- Inventory turnover
- Stock valuation
- Wastage value
- Stock discrepancy

## Customer Analytics

- Repeat customers
- Average order value
- Customer purchase frequency
- Popular combinations
- Retention trends

## Today's Action Centre

Build a dedicated dashboard section showing:

- Important alerts
- Predicted stock shortages
- Suggested purchases
- Low-demand periods
- Potential offers
- Supplier price increases
- Unusual expenses
- Business risks
- Recommended actions

Every recommendation must explain why it was generated.

The UI must display actual data from the backend, not hardcoded dashboard values.

---

# 9. INTELLIGENCE ENGINE — CORE AI/ML REQUIREMENTS

The intelligence engine is the central differentiator of DukaanIQ.

Implement the following engines as independent, testable modules.

Do not combine every type of analysis into one giant ML model.

## Engine A: Demand Forecasting

Predict:

- Daily sales
- Hourly sales
- Product demand
- Category demand
- Ingredient requirements
- Upcoming stock requirements

Support different forecasting horizons:

- Next day
- Next 7 days
- Next 30 days
- Longer-term planning when sufficient data is available

### Features to consider

- Day of week
- Weekends
- Month
- Seasonality
- Historical sales
- Discounts
- Selling price
- Product availability
- Stockouts
- Festivals
- Public holidays
- School holidays
- Salary periods
- Weather
- Temperature
- Rainfall
- Owner-entered local events
- Wedding and community event periods
- Business opening hours
- Local demand patterns
- Historical purchasing patterns

Do not assume all these factors affect every shop.

Measure whether a factor has predictive value for the specific business.

### Wedding-season requirement

An important use case is forecasting changes in fast-food sales during local wedding seasons.

Create a Local Event Calendar supporting:

- Manually entered events
- Local festivals
- Public holidays
- School holidays
- Business-specific events
- Relevant externally sourced calendar data

Allow the owner to mark expected wedding/event activity in their locality.

The forecasting pipeline should use these as candidate features and learn their relationship with the shop's historical demand.

A wedding event must not automatically imply declining fast-food sales.

Different business types and localities can experience different effects.

Distinguish correlation from causation.

### Recommended model strategy

Start with reliable baselines:

1. Historical average
2. Seasonal naive forecasting
3. Moving averages
4. Exponential smoothing

Then implement suitable ML models:

- CatBoost
- LightGBM
- Scikit-learn models
- Appropriate time-series models

Use deep learning only where actual data volume and evaluation results justify it.

### Forecasting requirements

- Time-based training and testing.
- No random splitting of time-series observations.
- Prevention of data leakage.
- Rolling backtesting.
- WAPE, MAE, RMSE and suitable evaluation metrics.
- Prediction intervals where supported.
- Model version tracking.
- Model comparison.
- Confidence and data sufficiency indicators.

A new shop will not have historical sales.

Implement cold-start forecasting using clearly identified assumptions, category benchmarks and owner-entered information.

As real data accumulates, gradually transition towards business-specific predictions.

Do not fabricate prediction accuracy.

Do not use synthetic sales data as evidence of real-world model performance.

## Engine B: Product Recommendation and Market Basket Analysis

Use sales transaction data to identify products commonly purchased together.

Explore:

- Apriori
- FP-Growth
- Association Rule Mining

Calculate:

- Support
- Confidence
- Lift
- Frequency
- Contribution margin
- Basket value

Examples:

- Burger + Fries
- Momos + Cold Drink
- Tea + Biscuits
- Milk + Bread
- Shampoo + Conditioner

Recommendations should be based on actual associations and profitability.

Do not recommend bundles solely because customers frequently buy products together.

## Engine C: Offer and Promotion Optimisation

Recommend suitable promotions.

Examples:

- Combo offers
- Buy-one-get-one offers
- Happy hours
- Add-on offers
- Clearance discounts
- Loyalty offers
- Weekday offers
- Festival promotions

For every recommendation, estimate:

- Baseline demand
- Expected additional orders
- Discount cost
- Variable costs
- Incremental contribution
- Promotion ROI
- Potential cannibalisation
- Confidence and assumptions

Initially use rule-based and data-driven recommendations.

Later implement controlled experiments and uplift modelling.

Never automatically change product prices or activate promotions without owner approval.

## Engine D: Smart Replenishment

Predict when an item should be reordered and in what quantity.

Use:

- Expected demand
- Current stock
- Supplier lead time
- Safety stock
- Outstanding purchase orders
- Minimum order quantity
- Available purchasing budget
- Expiry
- Storage capacity

A baseline replenishment calculation can use:

Reorder Quantity = Expected Lead-Time Demand + Safety Stock - Available Stock - Outstanding Orders

However, implement proper inventory-aware calculations and edge-case handling.

The system should explain suggested purchase quantities.

## Engine E: Dynamic Pricing Intelligence

Provide price-change suggestions based on:

- Purchase cost
- Contribution margin
- Competitor prices, where verified data is available
- Historical demand
- Price elasticity, when sufficient data exists
- Discounts
- Supplier price fluctuations
- Business objectives

Implement what-if scenarios.

Example:

"What happens to my expected contribution if I increase the selling price from ₹120 to ₹130?"

Do not pretend to know the demand response without historical or experimental evidence.

Do not automatically update selling prices.

## Engine F: Business Risk and Opportunity Detection

Detect:

- Declining revenue
- Unexpected sales changes
- Margin reduction
- Purchase cost increases
- Unusual expenses
- Repeated stock discrepancies
- Excessive wastage
- Slow-moving stock
- Frequent stockouts
- Supplier delays
- Unprofitable promotions

Generate actionable and prioritised alerts.

Avoid flooding the shopkeeper with unnecessary notifications.

---

# 10. GENAI BUSINESS COPILOT

Build a conversational AI assistant available inside the application.

Its purpose is to allow owners to understand their business through natural-language questions.

Support English and Hindi initially, with Hinglish-friendly interaction.

Example questions:

- "Meri sales pichhle hafte kyun kam hui?"
- "Kal kya purchase karna chahiye?"
- "Mere sabse profitable products kaunse hain?"
- "Wednesday ko koi offer nikalna chahiye?"
- "Burger ki price ₹120 se ₹130 kar doon?"
- "Mere paas ₹20,000 ka purchasing budget hai, kya order karun?"
- "Mujhe monthly business report bana kar do."
- "Kaunse supplier ke rates increase hue hain?"
- "Agle hafte meri demand kaisi reh sakti hai?"

### Architecture

Implement an LLM provider abstraction.

Do not tightly couple the entire system to one model provider.

Use tool calling and structured outputs.

Possible tools:

- get_sales_summary
- get_product_profitability
- get_inventory_status
- get_purchase_history
- get_supplier_comparison
- get_demand_forecast
- get_business_expenses
- get_promotion_performance
- generate_purchase_recommendation
- generate_business_report
- run_price_scenario

The LLM must not independently invent business calculations.

All financial numbers and inventory calculations must come from deterministic backend services.

### AI Safety

- Tenant-scoped tool access.
- Role-based permissions.
- Read-only by default.
- Approval before important actions.
- Structured schema validation.
- Tool-call auditing.
- Prompt injection protection.
- Uploaded document sanitisation.
- Token usage monitoring.
- Provider error handling.
- Rate limits.
- Cost tracking.

Never expose the database directly to an LLM.

Never allow the LLM to bypass backend authorisation.

Do not automatically create purchase orders, modify stock or alter prices without explicit approval.

### Business explanations

Every important AI-generated recommendation must be linked to its source data.

For example:

"Buy 40 additional burger buns."

The explanation should show:

- Available inventory
- Expected demand
- Supplier lead time
- Safety stock
- Calculation method
- Data freshness
- Forecast model version
- Confidence

The user must be able to understand and challenge the recommendation.

---

# 11. GENAI DOCUMENT INTELLIGENCE

Build an invoice and supplier quotation processing module.

Allow owners to upload:

- PDF invoices
- Scanned invoices
- Images
- Supplier quotations
- Excel files
- CSV files

Extract relevant fields:

- Supplier name
- Invoice number
- Invoice date
- Product
- Quantity
- Unit
- Rate
- Tax details
- Total amount
- Discounts
- Additional charges

The system should normalise extracted information into the product and supplier catalogue.

Use OCR/document extraction and LLM-assisted normalisation where appropriate.

Requirements:

- Preserve the original document.
- Show extracted values.
- Record extraction confidence.
- Validate totals.
- Detect possible duplicate documents.
- Allow manual correction.
- Require approval before creating financial or inventory transactions.

Do not silently create or modify purchase transactions from an uploaded invoice.

Every extracted price must retain its source and date.

---

# 12. INDIAN MARKET REQUIREMENTS

India is the primary market.

The product must be designed around actual Indian business workflows.

## General requirements

- INR currency
- Asia/Kolkata timezone by default
- Indian number formatting
- Indian date formatting
- UPI payment recording
- Cash payment recording
- Card payment recording
- Thermal printer support
- Hindi and English interface
- Regional language-ready architecture
- PIN code and state information
- Indian financial-year reporting
- Indian festival calendars
- Importable Excel and CSV records

## GST configuration

GST must be configurable and must not be compulsory for every shop.

Support statuses such as:

- Unregistered
- Regular GST registered
- Composition scheme
- Unknown / Requires verification

For an unregistered business:

- Do not require GSTIN.
- Generate ordinary commercial bills or cash memos.
- Do not collect GST as tax.
- Do not issue an invalid GST tax invoice.
- Allow normal sales, purchase, inventory and profit tracking.

For eligible registered businesses:

- GSTIN
- Tax configuration
- Applicable CGST, SGST and IGST
- HSN/SAC
- Tax invoices
- Bill of supply
- Credit/debit notes
- Tax reports
- Applicable e-invoicing support

Support composition scheme restrictions.

Implement GST as a dedicated, configurable tax module.

Do not hardcode tax rates and legal thresholds throughout the application.

Tax rules should have effective dates and version history.

Preserve historical invoice data if a business changes GST registration status.

Build a compliance guidance workflow and clearly distinguish information entered by the business from verified registration information.

## FSSAI configuration

FSSAI must not be a mandatory software signup field.

For non-food businesses, it should be marked not applicable.

For food businesses, support statuses such as:

- Registration/licence recorded
- Pending
- Not provided
- Needs verification
- Applicable deemed-registration category, where legally supported

Store applicable details and expiry/renewal reminders.

Allow food businesses to use billing, inventory and operational modules even when their licence information has not been entered.

However:

- Do not tell a food business that FSSAI registration is unnecessary merely because it is small.
- Do not misrepresent compliance.
- Display appropriate guidance and warnings.
- Provide links to official FSSAI/FoSCoS resources.
- Avoid legal conclusions based only on a turnover field.

## Other compliance

Create an extensible Business Compliance Centre for:

- Shops and Establishments requirements
- Local trade permissions
- Food safety
- Fire safety, where applicable
- Employment-related records
- Applicable weights and measures requirements
- Business registrations

Requirements vary by location and activity.

The application should provide configurable checklists and official reference links, not pretend to be a legal authority.

### Regulatory verification instruction

Before implementing jurisdiction-specific compliance rules, research their current status using official Indian government sources.

Prioritise:

- GST Council
- GST Portal
- CBIC
- FSSAI
- FoSCoS
- Ministry of Corporate Affairs, where relevant
- MeitY
- Official state government websites
- Applicable official municipal sources

Record:

- Source URL
- Verification date
- Applicable jurisdiction
- Effective date
- Rule version

Do not hardcode regulatory figures based on old tutorials or unofficial blogs.

Make regulatory updates configurable.

---

# 13. TECHNICAL STACK

Use a modular, maintainable and production-oriented technology stack.

Choose current stable versions compatible with each other and pin dependencies.

Do not use outdated packages merely because an old tutorial recommends them.

## Frontend

- Next.js
- React
- TypeScript
- Tailwind CSS
- shadcn/ui
- Recharts or another maintained charting library
- React Query/TanStack Query
- Zod for frontend validation where useful
- Progressive Web App capabilities

The UI must be responsive and practical.

Create separate interfaces for:

- Owner dashboard
- POS
- Inventory
- Procurement
- Business analytics
- AI copilot
- Platform administration

## Backend

- Python
- FastAPI
- Pydantic v2
- SQLAlchemy 2
- Alembic

Use a modular monolith initially.

Avoid premature microservice architecture.

Keep business domains isolated inside well-defined modules.

## Database

- PostgreSQL
- Redis

Use PostgreSQL as the primary transactional database for both cloud and local business server deployments.

The architecture should support separate local and cloud database instances.

Use:

- Proper foreign keys
- Transactions
- Constraints
- Indexes
- Migrations
- Tenant-aware access
- Audit history
- Optimised reporting queries

Use database row-level security or a demonstrably robust equivalent tenant-isolation mechanism.

## Background Jobs

- Celery with Redis, or a justified alternative

Use background processing for:

- Data imports
- Invoice extraction
- Forecast generation
- Model training
- Scheduled reports
- Data synchronisation
- Alerts
- Backups

## AI/ML

- NumPy
- Pandas
- Scikit-learn
- CatBoost
- LightGBM
- Appropriate time-series libraries
- MLflow
- PyTorch only where justified

## GenAI

- Provider abstraction
- LangGraph where agent orchestration is useful
- Pydantic structured outputs
- Controlled business tools
- pgvector only where document retrieval genuinely needs it

## Infrastructure

- Docker
- Docker Compose
- GitHub Actions
- OpenTelemetry
- Prometheus
- Grafana
- Sentry
- Structured logging

Object storage should use an S3-compatible abstraction for uploaded documents and backups.

Do not place sensitive documents in public directories.

---

# 14. SOFTWARE ARCHITECTURE AND ENGINEERING PRINCIPLES

The backend should be domain-oriented.

Suggested modules:

- identity
- organisations
- stores
- users
- roles
- products
- categories
- inventory
- recipes
- suppliers
- procurement
- purchasing
- sales
- billing
- payments
- expenses
- finance
- customers
- promotions
- analytics
- forecasting
- recommendations
- ai_copilot
- document_intelligence
- compliance
- subscriptions
- licensing
- notifications
- synchronisation
- audit
- observability

Keep business logic separate from API routes.

Implement reusable service classes, repositories or another consistent data access pattern.

Use dependency injection appropriately.

Use Pydantic schemas to validate input and output.

Implement pagination, filtering and sorting for listing endpoints.

Implement consistent API error handling.

Maintain API versioning.

Use OpenAPI documentation.

Avoid:

- Giant route files
- Giant React components
- Business logic inside JSX
- Duplicated calculations
- Hardcoded demo data in production screens
- Excessive global state
- Circular dependencies
- Broad exception handling that hides failures
- Silent database errors

Document major architectural decisions.

---

# 15. DATABASE DESIGN

Develop a proper multi-tenant relational schema.

At minimum, evaluate these entities.

## Identity and organisation

- organisations
- stores
- users
- roles
- permissions
- user_roles
- devices
- sessions

## Products and inventory

- products
- product_categories
- product_variants
- units
- barcodes
- ingredients
- recipes
- recipe_items
- inventory_locations
- stock_movements
- inventory_batches
- stock_adjustments
- stock_counts
- wastage_records

## Sales and payments

- sales
- sale_items
- payments
- refunds
- returns
- invoices
- invoice_items
- cash_registers
- register_closings

## Procurement

- suppliers
- supplier_products
- supplier_quotations
- purchase_orders
- purchase_order_items
- goods_received_notes
- grn_items
- purchase_invoices
- purchase_invoice_items

## Finance

- expenses
- expense_categories
- financial_entries
- cost_records
- price_history

## Customers and marketing

- customers
- customer_transactions
- loyalty_accounts
- promotions
- promotion_rules
- promotion_results

## Intelligence

- forecasts
- forecast_predictions
- model_registry_records
- model_evaluations
- recommendations
- recommendation_feedback
- basket_associations
- business_events
- demand_features

## AI and documents

- ai_conversations
- ai_messages
- ai_tool_calls
- document_uploads
- extracted_document_fields
- document_processing_jobs

## Compliance and billing configuration

- business_compliance
- tax_configurations
- tax_rule_versions
- food_licence_records
- compliance_alerts
- subscription_plans
- subscriptions
- software_licences
- licence_activations

## Synchronisation and auditing

- sync_events
- sync_cursors
- sync_conflicts
- audit_logs
- data_quality_events
- system_events

This is an initial domain inventory, not an instruction to blindly create every table with arbitrary columns.

Design the final schema using clear relationships, appropriate normalisation and practical business requirements.

Important constraints:

1. All business-owned data must be tenant-scoped.
2. Branch-specific data must be store-scoped where applicable.
3. Money calculations must use Decimal/numeric, not floating-point arithmetic.
4. Historical prices must be preserved.
5. Financial history must be auditable.
6. Inventory movements must be traceable.
7. Transactions must have appropriate idempotency controls.
8. Deletion must respect financial and audit requirements.
9. All critical timestamps should be stored consistently, with timezone-aware interpretation.
10. Avoid unnecessary collection of personal data.

---

# 16. DATA ENGINEERING AND DATA QUALITY

A forecasting engine is only useful when its underlying data is reliable.

Build a separate data quality layer.

Detect:

- Missing transaction records
- Duplicate bills
- Invalid product references
- Missing purchase costs
- Invalid units
- Negative or impossible stock movements
- Missing opening inventory
- Stock reconciliation differences
- Missing timestamps
- Inconsistent supplier invoices
- Suspicious or unusual values

Provide data quality reports.

Do not train models blindly on incomplete or corrupted data.

Record the source and freshness of relevant fields.

Support:

- CSV imports
- Excel imports
- Data validation
- Mapping columns to platform fields
- Preview before importing
- Duplicate detection
- Import error reports
- Rollback where appropriate

Allow new shops to import historical sales if records are available.

---

# 17. TRAINING DATA AND DATASET STRATEGY

Do not make the product dependent on a single Kaggle dataset.

Use three data sources.

## A. Public datasets

Research relevant retail and time-series datasets for model experimentation.

Examples of datasets to investigate include:

- M5 Forecasting
- Corporación Favorita Grocery Sales
- Suitable retail market basket datasets
- Relevant publicly available time-series benchmarks

Check licences and usage rights before incorporating data.

These datasets should be used for experimentation and benchmarking, not presented as directly representative of every Indian retailer.

## B. Synthetic data

Generate realistic synthetic data for:

- Fast-food outlets
- Kirana stores
- Restaurants
- General retail

Generate:

- Sales transactions
- Product catalogues
- Purchasing records
- Stock movements
- Supplier records
- Expense records
- Seasonal demand
- Events
- Recipe consumption
- Stockouts
- Price changes

Synthetic data must be clearly labelled.

Use it for development, automated testing, demos and initial pipeline validation.

Never claim that a model has real-world forecasting accuracy because it performed well on synthetic data.

## C. Real pilot-shop data

Design a secure and consent-based process to collect authorised business transaction data.

Support appropriate anonymisation and aggregation.

Eventually use real data to improve:

- Demand forecasting
- Product associations
- Category benchmarks
- Replenishment predictions
- Offer recommendations

Do not use one business's identifiable customer data to train another business's model.

---

# 18. ML LIFECYCLE AND MLOPS

Build a maintainable ML pipeline.

Required capabilities:

- Data extraction
- Data validation
- Feature engineering
- Training
- Evaluation
- Model comparison
- Model registration
- Prediction
- Model monitoring
- Drift detection
- Retraining
- Version tracking

Use MLflow or an equivalent tracking framework.

Each prediction should retain:

- Model name
- Model version
- Generated timestamp
- Input data freshness
- Prediction horizon
- Predicted value
- Uncertainty information where available
- Relevant feature information

Do not overwrite model history.

Provide an evaluation dashboard.

Use suitable time-series backtesting.

For demand forecasts, monitor suitable metrics such as WAPE and MAE.

Support evaluation at product, category and store levels.

Build retraining workflows but do not deploy a worse model automatically.

A new model should be evaluated against the currently deployed model before promotion.

---

# 19. BUSINESS RECOMMENDATION ENGINE

Create a central recommendation service.

It should combine:

- Rules
- Business constraints
- Forecast results
- Financial calculations
- ML predictions
- Owner preferences

Every recommendation should have:

- Recommendation ID
- Business ID
- Store ID
- Recommendation type
- Priority
- Suggested action
- Supporting data
- Expected financial impact
- Assumptions
- Confidence
- Model/rule version
- Generated date
- Expiry
- Status
- Owner feedback

Recommendation statuses:

- New
- Viewed
- Accepted
- Rejected
- Modified
- Completed
- Expired

Example:

"Purchase 30 additional milk packets for tomorrow."

Explain:

- Current stock: 12
- Forecast requirement: 35
- Safety stock: 7
- Outstanding purchase quantity: 0
- Suggested order: 30

These numbers are examples only; implement real calculations.

Learn from accepted and rejected suggestions.

Do not treat owner acceptance as proof that a recommendation increased profit.

Track the actual outcome separately.

---

# 20. OBSERVABILITY, MONITORING AND TRACING

Implement proper observability from the beginning.

## Application observability

Use:

- Structured logs
- Metrics
- Distributed traces
- Error tracking
- Health checks

Monitor:

- API latency
- Error rates
- Database performance
- Background jobs
- Sync failures
- POS failures
- CPU and memory consumption
- Availability

## ML observability

Monitor:

- Forecast accuracy
- Data drift
- Model drift
- Prediction distribution
- Model version
- Training failures
- Prediction latency

## LLM observability

Monitor:

- Model provider
- Token usage
- Request latency
- Tool-call failures
- Invalid structured outputs
- Cost per business
- Rate limits
- Failed requests

Avoid logging sensitive customer information, passwords, tokens or private documents.

## Business auditability

The owner should be able to understand why a recommendation was generated.

Preserve relevant references to:

- Input data
- Forecasts
- Cost calculations
- Business rules
- Model version
- Owner action

This must be implemented as an audit mechanism, not merely text generated by the LLM.

---

# 21. SECURITY AND PRIVACY

Security is a core requirement.

Implement:

- Secure authentication
- Password hashing
- Session management
- JWT or another appropriately designed authentication mechanism
- RBAC
- Tenant isolation
- Input validation
- Rate limiting
- CORS configuration
- CSRF protection where applicable
- SQL injection protection
- XSS protection
- Secure file upload handling
- Secrets management
- Encryption in transit
- Encryption at rest where appropriate
- Audit logging
- Backup security

Follow data minimisation principles.

Provide appropriate workflows for user consent, data access, export, correction, retention and deletion.

Review applicable Indian data protection requirements before deployment.

Uploaded supplier invoices and customer documents may contain sensitive information. Protect these documents from public access.

AI-generated outputs must not reveal one tenant's data to another tenant.

Perform security tests on all tenant-scoped endpoints.

Never place secrets in source code, logs or frontend bundles.

---

# 22. UI/UX DESIGN REQUIREMENTS

The application must look like a professional commercial product.

It should not resemble a generic AI-generated admin template.

Design for actual Indian shopkeepers, many of whom may have limited technical knowledge.

## Design principles

- Clean and modern
- Light theme as the primary theme
- Simple navigation
- Readable typography
- Clear icons
- Responsive design
- Fast POS workflows
- Low information overload
- Meaningful empty states
- Useful loading states
- Useful error messages
- Consistent forms and tables
- Accessible contrast

Dark mode can be supported as an optional theme.

## Main application navigation

- Overview
- POS
- Products
- Inventory
- Purchases
- Suppliers
- Sales
- Customers
- Expenses
- Analytics
- Forecasting
- Recommendations
- AI Copilot
- Reports
- Compliance
- Settings

Show only relevant modules depending on the business profile and user permissions.

## Important UX requirement

Separate the operational interface from the analytics interface.

A cashier should reach the billing screen quickly.

An owner should find profitability and recommendations quickly.

Do not force every user to navigate through dozens of analytics cards.

## Language support

Build an internationalisation structure.

Initially support:

- English
- Hindi

Ensure the design can support Hinglish-friendly AI conversations and additional Indian languages later.

Do not hardcode UI text throughout components.

---

# 23. REPORTS AND EXPORTS

Allow owners to generate:

- Daily sales reports
- Weekly sales reports
- Monthly sales reports
- Product-wise reports
- Category reports
- Profitability reports
- Inventory reports
- Purchase reports
- Supplier comparison reports
- Wastage reports
- Expense reports
- Forecast reports
- Recommendation impact reports

Support PDF, CSV and Excel exports where appropriate.

Reports must use actual database information.

Make date ranges configurable.

Clearly identify estimates versus actual financial values.

---

# 24. EXTERNAL INTEGRATIONS

Design integrations through separate provider interfaces.

Potential integrations:

- UPI payment-related workflows
- Thermal printers
- Barcode scanners
- WhatsApp Business Platform
- Weather data providers
- Public holiday/calendar providers
- Supplier catalogues or APIs
- Document storage
- Email notifications
- LLM providers
- Cloud object storage

Do not invent API endpoints or credentials.

Check current official documentation.

If credentials are missing:

1. Implement the interface.
2. Create configuration variables.
3. Add mocks for tests.
4. Provide a setup guide.
5. Clearly identify the integration as awaiting credentials.

## External prices

Where supplier catalogues or other verified pricing sources are available, support importing current prices.

Store:

- Price
- Supplier/source
- Product mapping
- Currency
- Quantity/unit
- Date collected
- Applicable conditions
- Confidence or verification status

Do not scrape websites in violation of their terms.

Do not represent outdated or inferred prices as verified current prices.

---

# 25. TESTING STRATEGY

Testing must not be treated as a final optional task.

Implement:

## Backend tests

- Unit tests
- Integration tests
- API tests
- Database tests
- Authentication tests
- Permission tests
- Tenant isolation tests
- Transaction tests
- Inventory calculation tests
- Tax calculation tests

## Frontend tests

- Component tests
- Form validation tests
- Navigation tests
- POS workflow tests
- Owner dashboard tests

## End-to-end tests

Use Playwright or an appropriate alternative.

Test complete business workflows.

### Required acceptance scenarios

**Scenario 1: Unregistered Kirana shop**

- Create a new grocery business.
- Select unregistered GST configuration.
- Add products.
- Add suppliers.
- Record opening stock.
- Make sales.
- Issue an ordinary commercial bill without GST collection.
- Record expenses.
- View profitability.

The system must not demand GSTIN to use the product.

**Scenario 2: Small Fast-Food Business**

- Create a fast-food outlet.
- Configure food compliance information.
- Create ingredients.
- Configure a burger recipe.
- Create menu items.
- Add ingredient stock.
- Make a sale.
- Automatically consume ingredient quantities.
- Calculate expected contribution.
- Display remaining inventory.

Missing FSSAI information should trigger appropriate guidance without disabling ordinary POS functionality.

**Scenario 3: Restaurant**

- Create a restaurant.
- Configure tables.
- Create an order.
- Generate a KOT.
- Change order status.
- Add further items.
- Generate the final bill.
- Update inventory appropriately.

**Scenario 4: General Retail Shop**

- Create a clothing store.
- Add product variants.
- Assign sizes and colours.
- Generate SKUs and barcodes.
- Make a sale.
- Process a return.
- Update inventory accurately.

**Scenario 5: Offline POS**

- Start the local business server.
- Disconnect internet connectivity.
- Make sales.
- Generate bills.
- Update inventory.
- Restore internet connectivity.
- Synchronise pending records.
- Confirm that no duplicate transactions are generated.

**Scenario 6: Tenant Isolation**

- Create two businesses.
- Add products and transactions to both.
- Attempt cross-tenant API access.
- Verify that no tenant can access another tenant's data.

**Scenario 7: Intelligence**

- Generate historical sample business transactions.
- Generate a forecast.
- Show the forecast and assumptions.
- Generate a purchase recommendation.
- Compare the recommendation with actual stock.
- Record owner acceptance or rejection.
- Show the corresponding audit history.

**Scenario 8: AI Copilot**

- Ask a question about sales.
- Retrieve the correct tenant-scoped records.
- Calculate the answer through backend services.
- Return a grounded explanation.
- Verify that the LLM cannot access another business's information.

---

# 26. DEPLOYMENT AND INFRASTRUCTURE

Prepare separate deployment configurations for:

## Development

Docker Compose should start the necessary services.

A developer should be able to clone the repository, configure environment variables and start the application using documented commands.

## Local Business Server

Provide containerised local installation.

Include:

- Local PostgreSQL
- Local API
- Local sync service
- Local POS connectivity
- Persistent storage
- Health checks
- Backup and restore scripts
- Upgrade process

Document supported hardware and operating-system requirements.

## Cloud

Provide deployment-ready configurations for:

- Backend API
- Frontend
- Cloud PostgreSQL
- Redis
- Background workers
- ML workers
- Object storage
- Observability

Avoid hardcoding one cloud provider into core business logic.

Use environment-based configuration.

## CI/CD

Create GitHub Actions workflows for:

- Linting
- Formatting
- Type checking
- Backend tests
- Frontend tests
- Build verification
- Dependency checks
- Container build
- Deployment workflows where configured

Do not deploy untested database migrations automatically to production.

Provide rollback and recovery documentation.

---

# 27. PROJECT STRUCTURE AND DOCUMENTATION

Create a maintainable monorepo.

A suggested starting structure:

```text
DukaanIQ/
│
├── apps/
│   ├── web/
│   │   ├── src/
│   │   ├── public/
│   │   └── tests/
│   │
│   ├── platform-admin/
│   │
│   └── pos/
│
├── services/
│   ├── api/
│   │   ├── app/
│   │   │   ├── core/
│   │   │   ├── identity/
│   │   │   ├── organisations/
│   │   │   ├── products/
│   │   │   ├── inventory/
│   │   │   ├── procurement/
│   │   │   ├── sales/
│   │   │   ├── billing/
│   │   │   ├── finance/
│   │   │   ├── compliance/
│   │   │   ├── analytics/
│   │   │   ├── forecasting/
│   │   │   ├── recommendations/
│   │   │   ├── ai_copilot/
│   │   │   ├── document_intelligence/
│   │   │   └── synchronisation/
│   │   └── tests/
│   │
│   ├── worker/
│   ├── sync-agent/
│   └── ml/
│       ├── data/
│       ├── features/
│       ├── models/
│       ├── evaluation/
│       └── pipelines/
│
├── packages/
│   ├── shared-types/
│   ├── ui/
│   └── api-client/
│
├── infrastructure/
│   ├── docker/
│   ├── edge/
│   ├── cloud/
│   ├── monitoring/
│   └── scripts/
│
├── datasets/
│   ├── synthetic/
│   └── sample/
│
├── docs/
│   ├── PRD.md
│   ├── ARCHITECTURE.md
│   ├── DATABASE.md
│   ├── API.md
│   ├── SYNC_DESIGN.md
│   ├── ML_STRATEGY.md
│   ├── SECURITY.md
│   ├── COMPLIANCE.md
│   ├── DEPLOYMENT.md
│   └── USER_GUIDE.md
│
├── scripts/
├── tests/
├── docker-compose.yml
├── .env.example
├── README.md
└── LICENSE
```

Adjust the structure where necessary, but maintain clear domain separation.

## Documentation requirements

Provide:

- Complete setup instructions
- Architecture explanation
- Database relationships
- Environment variable reference
- API documentation
- Local server deployment
- Cloud deployment
- Synchronisation troubleshooting
- ML training instructions
- AI integration instructions
- Backup and recovery
- Security configuration
- Testing instructions
- User guide

Documentation must match the actual code.

Do not document functionality that has not been implemented.

---

# 28. IMPLEMENTATION METHODOLOGY

This product is large.

Do not attempt to generate the entire application in one uncontrolled code-generation operation.

Implement incrementally while preserving the complete architecture.

However, do not use the size of the project as an excuse to stop after generating a roadmap.

The application must progressively become functional.

## Phase 0: Repository inspection and planning

First:

1. Inspect the existing project directory.
2. Identify existing files and dependencies.
3. Preserve useful existing code.
4. Identify the development environment.
5. Create the architecture and implementation plan.
6. Define key technical decisions.
7. Identify external dependencies.
8. Prepare the database design.

If the repository is empty, initialise it.

If a repository already exists, do not destructively replace it.

Deliver the necessary architecture documentation and move immediately into implementation.

## Phase 1: Working application foundation

Implement:

- Monorepo structure
- Frontend
- Backend
- PostgreSQL
- Database migrations
- Authentication
- Multi-tenancy
- Business onboarding
- Business profiles
- RBAC
- Docker Compose
- Health checks

At this stage, the user must be able to register, log in, create a business and access its dashboard.

## Phase 2: Operational business platform

Implement:

- Products
- Categories
- Suppliers
- POS
- Billing
- Payments
- Purchasing
- Inventory
- Expenses
- Sales history
- Returns

Implement the complete operational workflows for all four business profiles.

## Phase 3: Industry-specific functionality

Complete:

- Fast-food recipe and ingredient management.
- Grocery SKUs, batches and expiry.
- Restaurant tables, KOT and order management.
- Generic retail variants and barcode workflows.

Validate that shared features remain reusable.

## Phase 4: Financial analytics

Implement:

- Revenue calculations
- Gross profit
- Contribution margin
- Operating expenses
- Profitability reports
- Product performance
- Inventory valuation
- Sales analytics

Validate figures against independently calculated test cases.

## Phase 5: Intelligence engine

Implement:

- Data preparation
- Data quality
- Baseline forecasting
- ML forecasting
- Basket analysis
- Replenishment
- Product recommendations
- Offer recommendations
- Risk detection
- MLflow integration

Use seeded synthetic data for local testing, while clearly distinguishing it from real business predictions.

## Phase 6: GenAI

Implement:

- Provider abstraction
- Business Copilot
- Tool calling
- Invoice extraction
- Supplier comparison
- Business report generation
- Recommendation explanations
- Approval workflows
- Usage tracking

## Phase 7: Hybrid operations

Implement:

- Local server deployment
- Offline POS
- Local database
- Synchronisation queues
- Conflict handling
- Retry workflows
- Multi-branch capabilities
- Cloud intelligence communication

Perform actual disconnection and reconnection tests.

## Phase 8: Commercial and compliance modules

Implement:

- GST configuration
- FSSAI records
- Compliance Centre
- Subscription plans
- One-time software licensing
- Entitlement management
- Platform Admin

## Phase 9: Production hardening

Implement:

- Security testing
- Observability
- Monitoring
- Backups
- Recovery testing
- CI/CD
- Performance testing
- End-to-end testing
- Deployment documentation

Do not mark this phase complete merely because Docker containers start successfully.

---

# 29. DEVELOPMENT RULES — STRICTLY FOLLOW

These rules are mandatory.

### Rule 1: Build working functionality

Do not generate placeholder buttons that do nothing.

Do not generate frontend charts that use hardcoded arrays as if they were real business records.

Do not generate fake AI recommendations.

Do not use static JSON as the final data source.

All operational workflows must use real backend endpoints and database records.

### Rule 2: No fake AI

Do not label ordinary hardcoded rules as machine learning.

If an ML model has not been trained, display that status honestly.

If a prediction is based on limited historical data, explain its limitations.

### Rule 3: No fake integrations

Do not claim an external integration works without valid credentials and successful testing.

Provide mock implementations for automated tests, but visibly distinguish them from real integrations.

### Rule 4: Maintain clean code

Write modular code.

Add type hints.

Use proper error handling.

Validate inputs.

Keep functions focused.

Add comments where business logic needs explanation.

Avoid unnecessary abstractions.

### Rule 5: Database integrity

Use transactions for critical financial and inventory operations.

Do not allow duplicate billing.

Do not silently lose stock movements.

Maintain audit history.

### Rule 6: Multi-tenancy

Test tenant isolation.

Never trust a tenant ID supplied by the frontend without validating the authenticated user's membership and permissions.

### Rule 7: Explainability

Every important recommendation must have supporting data and a reason.

### Rule 8: Realistic deployment

The application must be deployable outside the development environment.

Do not rely on absolute local filesystem paths.

Do not commit secrets.

### Rule 9: Documentation

Update documentation when implementation changes.

### Rule 10: Preserve working functionality

Do not replace existing working features with simplified placeholder implementations.

### Rule 11: Security

Never disable authentication or authorisation merely to make a demo work.

Seed accounts must be development-only and clearly documented.

### Rule 12: Continuous progress

At the end of each implementation phase:

- Run relevant tests.
- Fix the failures introduced by that phase.
- Update documentation.
- Report what is working.
- Report remaining work.
- Commit the work logically if Git is configured.

Continue to the next phase unless an actual external blocker prevents progress.

---

# 30. FINAL ACCEPTANCE CRITERIA

The project is considered a functional first release only when the following requirements are demonstrably satisfied.

## Operational requirements

- A business can register and configure its business profile.
- A user can create and manage products.
- A cashier can issue bills.
- Transactions are saved correctly.
- Purchases update inventory.
- Sales update inventory.
- Expenses can be recorded.
- The owner can view sales and profit analytics.
- Supplier history is available.
- Reports can be exported.

## Multi-industry requirements

- Fast-food recipes work.
- Grocery products, batches and expiry work.
- Restaurant table and KOT workflows work.
- Generic retail variants and barcode workflows work.

## Hybrid requirements

- Local server runs independently.
- POS can operate without an internet connection when connected to the local server.
- Offline transactions are retained.
- Transactions synchronise when connectivity returns.
- Duplicate transactions are prevented.
- Synchronisation failures are observable.

## Intelligence requirements

- Sales forecasting executes through a genuine prediction pipeline.
- Forecasts are stored with model information.
- Product associations are computed from actual transaction data.
- Replenishment recommendations use actual inventory.
- Recommendations can be accepted or rejected.
- Forecast accuracy is evaluated against held-out time periods.

## GenAI requirements

- The assistant can answer questions about actual business records.
- Tool access is tenant-scoped.
- Calculations use backend services.
- It can process supplier documents with human verification.
- Important business actions require approval.

## Production requirements

- Authentication and permissions work.
- Tenant isolation is tested.
- Database migrations work.
- Logs, metrics and traces are available.
- Backups and restoration procedures are documented and tested.
- Deployment instructions work in a clean environment.
- Secrets are properly managed.

---

# 31. INITIAL DEMO ENVIRONMENT

Create realistic demo businesses to demonstrate the application.

Create at least these four clearly labelled sample businesses:

1. A burger and momos outlet.
2. An Indian kirana store.
3. A small casual dining restaurant.
4. A clothing and general retail shop.

Each should contain realistic:

- Products
- Categories
- Suppliers
- Purchase history
- Sales transactions
- Inventory
- Expenses
- Customers where appropriate

Use a range of historical dates and realistic purchasing/selling relationships.

The sales data should include weekends, weekdays, changing prices, promotions, seasonal patterns, stockouts and other test conditions.

Use synthetic data only for demonstrations and testing.

Clearly mark demo accounts and demo data.

Provide a script to reset the demo environment.

---

# 32. WHAT I EXPECT FROM YOU AS THE AI AGENT

Your responsibility is not merely to suggest what should be developed.

I expect you to build the project.

Start by inspecting the repository.

Then:

1. Understand the complete product requirements.
2. Identify and document the architecture.
3. Set up the repository.
4. Implement the database and backend.
5. Implement the frontend.
6. Connect all operational workflows.
7. Implement the industry-specific modules.
8. Implement the analytics and intelligence components.
9. Implement the GenAI features.
10. Implement hybrid local/cloud functionality.
11. Implement observability and security.
12. Test the application.
13. Fix discovered bugs.
14. Document deployment and usage.
15. Continue expanding the implementation until the acceptance criteria are satisfied.

When choosing between a visually impressive but non-functional component and a simpler fully functional component, always choose the fully functional component.

When there is insufficient information, make a reasonable engineering decision, document the assumption and continue.

Ask me questions only when an essential external decision or credential genuinely prevents implementation.

Do not repeatedly ask me to approve ordinary engineering decisions.

Do not stop at Phase 0.

Do not tell me that a feature is complete unless it is actually implemented and tested.

At every milestone, provide a concise engineering report containing:

- Implemented functionality
- Files and modules created
- Database changes
- APIs implemented
- Tests executed
- Test results
- Current limitations
- Next implementation tasks

If you cannot finish the complete application within one execution session, leave the repository in a working state, maintain a detailed implementation checklist, and clearly identify the next steps. Never claim that unfinished functionality has been completed.

---

# FINAL PRODUCT OBJECTIVE

The final outcome must be a reliable, commercially structured, hybrid business management and intelligence platform for Indian small and medium businesses.

A shopkeeper should be able to:

- Run daily shop operations.
- Issue bills.
- Manage products.
- Manage inventory.
- Purchase from suppliers.
- Track expenses.
- Understand profitability.
- Predict future demand.
- Receive purchasing recommendations.
- Discover useful product combinations.
- Optimise promotions.
- Understand business risks.
- Ask business questions in natural language.
- Make informed business decisions using actual business data.

The platform should work for a small shop with limited infrastructure as well as provide an architecture that can scale to multiple branches and larger businesses.

**The most important objective is to make DukaanIQ genuinely useful to real shopkeepers, not merely technically impressive.**

Build it as a product that people can trust with their daily business operations and financial decisions.

**Start by inspecting the existing repository and implementing the project. Do not stop at planning.**