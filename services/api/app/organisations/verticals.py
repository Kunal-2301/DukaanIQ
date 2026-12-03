"""Vertical (industry) profiles. Common modules are shared; vertical modules are switched on per business type.
Owners can toggle optional modules later in Settings."""

COMMON_MODULES = [
    "pos",
    "products",
    "inventory",
    "suppliers",
    "procurement",
    "sales",
    "customers",
    "expenses",
    "analytics",
    "forecasting",
    "recommendations",
    "copilot",
    "reports",
    "compliance",
    "documents",
]

VERTICALS: dict[str, dict] = {
    "qsr": {
        "label": "Fast food / QSR",
        "modules": ["recipes", "ingredients", "wastage", "expiry", "combos", "hourly_forecast", "promotions"],
        "is_food": True,
        "default_categories": ["Burgers", "Momos", "Sandwiches", "Beverages", "Sides", "Ingredients", "Packaging"],
    },
    "kirana": {
        "label": "Grocery / Kirana",
        "modules": ["barcodes", "batches", "expiry", "unit_conversions", "wholesale_prices", "promotions"],
        "is_food": True,
        "default_categories": ["Staples", "Dairy", "Snacks", "Beverages", "Personal Care", "Household"],
    },
    "restaurant": {
        "label": "Restaurant / Cafe",
        "modules": ["recipes", "ingredients", "tables", "kot", "wastage", "expiry", "promotions"],
        "is_food": True,
        "default_categories": ["Starters", "Main Course", "Breads", "Beverages", "Desserts", "Ingredients"],
    },
    "retail": {
        "label": "General retail",
        "modules": ["variants", "barcodes", "returns", "promotions"],
        "is_food": False,
        "default_categories": ["Apparel", "Footwear", "Accessories", "Household"],
    },
}


def modules_for(business_type: str) -> list[str]:
    v = VERTICALS.get(business_type)
    if not v:
        raise ValueError(f"Unknown business type {business_type}")
    return COMMON_MODULES + v["modules"]
