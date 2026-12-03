"""Permission catalogue and default (system) role templates.

Permissions are code-defined capabilities; roles are per-organisation and editable by the owner. System roles are
seeded on organisation creation from ROLE_TEMPLATES. Enforcement is always backend-side via `require_perm`.
"""

PERMISSIONS: dict[str, str] = {
    "org.manage": "Manage business profile, modules and settings",
    "users.manage": "Invite users, assign roles and store access",
    "roles.manage": "Create and edit roles",
    "stores.manage": "Create and edit stores/branches and devices",
    "tax.configure": "Configure GST status, tax rates and invoice series",
    "compliance.manage": "Manage compliance records (FSSAI, licences, checklists)",
    "products.view": "View products and prices",
    "products.manage": "Create and edit products, categories, units and barcodes",
    "prices.manage": "Change selling prices",
    "inventory.view": "View stock levels and movements",
    "inventory.adjust": "Record stock adjustments and wastage (within role limit)",
    "inventory.transfer": "Transfer stock between stores",
    "inventory.count": "Perform physical stock counts",
    "recipes.manage": "Create and edit recipes / bills of materials",
    "suppliers.view": "View suppliers",
    "suppliers.manage": "Create and edit suppliers and supplier price lists",
    "procurement.view": "View purchase orders, GRNs and purchase invoices",
    "procurement.po.create": "Create purchase requisitions and orders",
    "procurement.po.approve": "Approve purchase orders",
    "procurement.receive": "Receive goods (GRN) and purchase returns",
    "procurement.invoice": "Record purchase invoices and supplier payments",
    "sales.create": "Create bills / sales at the POS",
    "sales.view": "View sales history",
    "sales.return": "Process returns and refunds",
    "sales.cancel": "Cancel (void) bills",
    "sales.discount.override": "Apply discounts above the cashier limit",
    "register.manage": "Open and close cash registers",
    "restaurant.orders": "Manage tables, dine-in orders and KOTs",
    "customers.view": "View customers",
    "customers.manage": "Create and edit customers, loyalty",
    "expenses.view": "View expenses",
    "expenses.manage": "Record and edit expenses",
    "reports.sales": "View sales reports",
    "reports.financial": "View profit and financial reports",
    "analytics.view": "View business analytics dashboards",
    "forecasting.view": "View forecasts and model evaluations",
    "forecasting.run": "Trigger forecast training/generation",
    "recommendations.view": "View recommendations and alerts",
    "recommendations.act": "Accept, reject or modify recommendations",
    "promotions.manage": "Create and activate promotions",
    "ai.copilot.use": "Use the AI business copilot",
    "documents.upload": "Upload supplier invoices / quotations",
    "documents.approve": "Approve extracted documents into transactions",
    "data.import": "Import CSV/Excel data",
    "data.export": "Export reports and data",
    "audit.view": "View audit logs",
    "sync.manage": "View and resolve synchronisation status/conflicts",
    "billing.subscription.manage": "Manage subscription, licence and add-ons",
}

_ALL = set(PERMISSIONS)
_VIEW = {p for p in PERMISSIONS if p.endswith(".view")} | {"reports.sales", "reports.financial", "analytics.view"}

ROLE_TEMPLATES: dict[str, dict] = {
    "owner": {"name": "Business Owner", "permissions": _ALL, "limits": {}},
    "business_admin": {
        "name": "Business Admin",
        "permissions": _ALL - {"billing.subscription.manage"},
        "limits": {},
    },
    "store_manager": {
        "name": "Store Manager",
        "permissions": {
            "products.view", "products.manage", "prices.manage", "inventory.view", "inventory.adjust",
            "inventory.transfer", "inventory.count", "recipes.manage", "suppliers.view", "procurement.view",
            "procurement.po.create", "procurement.receive", "sales.create", "sales.view", "sales.return",
            "sales.cancel", "sales.discount.override", "register.manage", "restaurant.orders", "customers.view",
            "customers.manage", "expenses.view", "expenses.manage", "reports.sales", "analytics.view",
            "forecasting.view", "recommendations.view", "recommendations.act", "promotions.manage",
            "ai.copilot.use", "documents.upload", "data.export", "sync.manage",
        },
        "limits": {"inventory_adjust_max_value": "25000", "discount_max_percent": "30"},
    },
    "cashier": {
        "name": "Cashier",
        "permissions": {
            "products.view", "sales.create", "sales.view", "register.manage", "restaurant.orders",
            "customers.view", "customers.manage",
        },
        "limits": {"discount_max_percent": "10"},
    },
    "inventory_manager": {
        "name": "Inventory Manager",
        "permissions": {
            "products.view", "products.manage", "inventory.view", "inventory.adjust", "inventory.transfer",
            "inventory.count", "recipes.manage", "suppliers.view", "procurement.view", "procurement.receive",
            "documents.upload", "forecasting.view", "recommendations.view",
        },
        "limits": {"inventory_adjust_max_value": "10000"},
    },
    "accountant": {
        "name": "Accountant",
        "permissions": {
            "sales.view", "expenses.view", "expenses.manage", "reports.sales", "reports.financial",
            "analytics.view", "procurement.view", "procurement.invoice", "suppliers.view", "products.view",
            "inventory.view", "data.export", "audit.view", "documents.upload",
        },
        "limits": {},
    },
    "procurement_manager": {
        "name": "Procurement Manager",
        "permissions": {
            "products.view", "inventory.view", "suppliers.view", "suppliers.manage", "procurement.view",
            "procurement.po.create", "procurement.receive", "procurement.invoice", "documents.upload",
            "documents.approve", "forecasting.view", "recommendations.view", "recommendations.act",
            "ai.copilot.use",
        },
        "limits": {},
    },
    "analyst": {"name": "Read-only Analyst", "permissions": _VIEW | {"forecasting.view"}, "limits": {}},
}
