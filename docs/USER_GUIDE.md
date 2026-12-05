# DukaanIQ user guide

For shop owners, managers and cashiers, and for the DukaanIQ platform team. The interface is in English and Hindi:
switch with **English / हिन्दी** at the top of any screen. Names in **bold** are what you see on screen.

## Start

1. **Create an account** (`/register`) with your name, email and a password of at least 8 characters that is not only
   letters or only numbers.
2. **Set up the business**: choose the kind of business (fast food, grocery, restaurant, clothing/retail), its name,
   city and state, and its GST registration (regular, composition or unregistered, with the GSTIN when registered).
   This creates the business, a first store and the GST settings that bills use.
3. On **Overview**, the **Finish setting up** checklist lists what makes the figures and suggestions accurate:
   products and prices, opening stock, suppliers, GST, staff, FSSAI and licences. Hide it when you are done.

Each person sees only what their role allows. A cashier, for example, lands on **Billing** and cannot open the
owner's figures.

### On a phone or tablet

Open the address in Chrome and choose **Install app** or **Add to Home screen**. Billing then opens full screen, and
it can start without internet once it has been opened online on that device.

## Billing (POS)

**Billing** is built for touch screens and barcode scanners.

* Tap an item, or type or scan in **Search by name, or scan a barcode**. Use **One more / One less**, or tap the
  quantity to type it. Loose items ask for the weight. With many items, the screen shows the first 120 that match
  and **Show more** below them; searching, scanning or picking a category finds any item.
* **Order type** (counter, takeaway, delivery, dine-in) depends on the kind of business.
* **Offers** the owner has turned on apply by themselves when the bill qualifies (for example a happy hour, a combo
  price or buy one get one): the offer's name and amount show under the item and in **Offers**. One offer per item;
  when several fit, the bill gets the one that takes off the most. Offers do not use up the cashier's discount limit.
* **Discount** applies to the whole bill, in rupees or percent, within your role's discount limit.
* **Loyalty points** (when switched on under **Settings > Calendar and budgets**): add the customer's mobile number
  and their points show next to it; **Use points** takes them off the bill at the value per point you set. Points can
  be spent only while online (the server checks the balance); voiding the bill gives them back.
* **Charge ₹…** opens the payment: cash (type **Cash received** to see the change), UPI, card (last 4 digits or slip
  number only, never the full card number), wallet, credit (udhaar: needs the customer's mobile number) or split.
  Totals are rounded to the rupee as on the printed bill.
* **Print receipt** prints the bill, with the store's FSSAI number when one is recorded.
* **Register** opens and closes the cash drawer: opening cash, then at the end of the shift the cash counted, and
  DukaanIQ shows the expected cash and the difference.

### Without internet

When the connection drops, the top bar shows **Offline** and billing continues: bills are saved on the device
(**Saved on this device**, with a provisional number containing `OFF`) and **{n} waiting** shows how many have not
reached the server. They are sent automatically when the connection returns, each exactly once; a bill that was
already saved is never charged twice. Products and prices come from the last copy on the device (**Using saved
products and prices**); **Refresh products and prices** fetches the latest when online.

A shop with a **local server** keeps billing even when its internet is down, because the devices talk to the
server on the shop's network and the server sends everything to the cloud later. See
[DEPLOYMENT.md](DEPLOYMENT.md#local-business-server).

## Running the shop

| Screen | What you do there |
|---|---|
| **Tables & kitchen** (restaurants and QSR, when **Kitchen tickets** is on) | Start table, takeaway or delivery orders, add items with notes, **Send to kitchen**; the kitchen screen moves tickets from new to cooking to ready to served; bill the order when the guests leave |
| **Products** | Items, prices, GST rate, barcodes, sizes and colours, recipes (ingredients used per item) |
| **Stock** | Stock per store, adjustments with a reason, counts, wastage, batches and expiry. Every change is kept in a stock ledger that cannot be edited |
| **Purchases** | Purchase orders (draft, approve, send), goods received, supplier invoices; upload a supplier's bill to read it (AI reading needs the plan feature) and check every line before approving |
| **Suppliers** | Contacts, delivery days, prices, payments |
| **Bills** | Every bill; **return** some items (with or without putting them back in stock) or **void** a bill. Corrections never change the original bill: they are new records |
| **Customers** | Customers, credit (khata) balances and repayments |
| **Expenses** | Rent, salaries, utilities and other costs, one-off or recurring; they feed the profit figures |

## Understanding the business

* **Overview**: today's net sales, bills and gross profit compared with the same day last week, this month so far,
  the operating profit after recorded expenses, the last 30 days, and the **Action centre** with what needs
  attention. **How these figures are calculated** explains each number.
* **Analytics**: sales by day, hour, product, category and payment method; profit and loss; margins.
* **Forecasts**: expected sales for the coming days with a range, and the **reorder plan**: what to buy, from whom,
  and what waits for the purchasing budget (set under **Settings > Calendar and budgets**). Forecasts say how much
  history they used; with little data they are rough, and they say so.
* **Suggestions**: purchase, price, offer and risk suggestions, each with the reason and the figures behind it.
  Nothing changes until you act: **Create draft purchase order**, **Change the price** and **Create draft offer**
  ask for your confirmation, and drafts still need approving. Mark a suggestion **Done**, **Later** or dismiss it.
* **Ask DukaanIQ**: questions in plain language, such as "what sold best last week?". The assistant answers
  from your business's records through the same permissions you have, and shows its sources. The answer appears as
  it is written (**Checking your records…** while it looks something up). When no AI provider is
  configured, a built-in assistant answers common questions and says that it is not AI. AI use counts against the
  plan's monthly token allowance.
* **Reports**: daily, weekly and monthly sales, product and category profit, profit and loss, stock valuation,
  purchases, supplier prices, expenses and wastage, as CSV, Excel or PDF. (PDF cannot show
  Hindi product names yet; CSV and Excel can.) Under **Forecasts and suggestions**:
  * **Forecast vs actual**: each day's forecast and its range next to what was sold, and how far off it was.
  * **Forecast accuracy by item**: forecast quantity against quantity sold, worst first.
  * **Suggestion results**: what was suggested, what you decided, and what the records show since. Accepting a
    suggestion is not taken as proof that it worked: a price change is compared with the two weeks before it, and
    other changes in those weeks are not accounted for.

### Shared expenses with more than one store

An expense left as **whole business** (head-office rent, an accountant's fee) always counts in full in the business's
totals. For one store's profit, **Settings > Calendar and budgets > Shared expenses** decides what that store is charged:

| Choice | Each store is charged |
|---|---|
| **An equal share** (the default) | The expense divided by the number of active outlets; a warehouse takes none |
| **A share by its sales** | In proportion to net sales in the period you are looking at; equally when nothing was sold |
| **Nothing** | Only the store's own expenses |
| **The whole amount** | All of it, so the stores together show more cost than the business has |

The profit and loss of a store says how much shared expense there was and how much was charged. Equal and sales shares
can differ from the total by a few paise through rounding. With a local shop server, which holds only its own store's
sales, use equal shares on that server.

## Compliance

**Compliance** lists the licences and registrations that may apply to your kind of business and state (FSSAI,
shops and establishments, trade licence, fire safety, legal metrology, PF/ESI, Udyam, GST), each with official links. Record numbers and expiry dates
per store; DukaanIQ reminds you before they expire. Mark an item **not applicable** with your own note. DukaanIQ does
not decide which licence you need, and it does not check numbers with the government.

## Settings

| Section | What it holds |
|---|---|
| **Business** | Name, legal name, contact, address, timezone, financial year; **Modules**: switch off menu sections you do not use (billing, products, stock and bills are always on) |
| **Your account** | Your name, phone, language, and **Change password** (signs you out on your other devices) |
| **Branches** | Stores and warehouses, bill number prefixes |
| **Team and roles** | Add a person with a temporary password (shown once: they change it under **Your account**), their role and stores; make your own roles with exactly the permissions and limits you want |
| **GST and tax** | Registration, GSTIN, composition, and the rates in use with their source and the date they were checked |
| **Calendar and budgets** | Festivals and local events (forecasts use them), purchasing budgets, loyalty points, **Shared expenses** |
| **Plan and usage** | What your plan allows and what you use. Billing, stock, returns and exports are never blocked by a plan |
| **Shop servers** | Register a local server for a store; changes that need a decision after syncing |
| **Help and support** | Write to the DukaanIQ team and follow the conversation |

## Platform admin

For the DukaanIQ team only (accounts given a platform role with
`python -m app.platform.cli grant <email> super_admin`, or `support`). Open **Platform admin** (`/admin`); opened
with a business account, it says which account is signed in and offers **Sign in with another account**. Support staff can read
everything and answer support requests; changes to businesses, plans, licences, releases and regulatory figures need
a super admin. Every change is recorded in the audit log.

* **Overview**: service health (database, job queue, shop servers, assistant errors, configuration), businesses,
  estimated monthly revenue from plan prices (not payments received), assistant use, licences, support.
* **Businesses**: search, open a business to see its people, stores, plan use and shop servers; **Suspend** or
  **Reactivate** with a reason; **Change subscription** after a payment is arranged (there is no payment gateway).
* **Support requests**: answer, and set status and priority.
* **Plans**: limits and growth features. A **default** plan starts a trial for every new business. Editing limits
  or features creates a new version; current subscribers keep theirs unless you apply the change to them.
* **Licences**: for businesses that run DukaanIQ on their own server instead of a subscription. Issue a licence (the
  key is shown once), suspend, revoke, free an installation, or create an **offline token** for a server that never
  goes online.
* **Regulatory figures**: thresholds and formats from regulators, each version with its source and check date. A new
  version ends the previous one the day before it starts.
* **Usage and activity**: bills, assistant tokens and documents per business per month, shop servers, app releases,
  and the audit log.

Editing the compliance catalogue and marking records as verified are available through the API only
([API_REFERENCE.md](API_REFERENCE.md)).
