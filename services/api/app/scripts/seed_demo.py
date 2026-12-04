"""Demo environment: four clearly labelled, SYNTHETIC businesses with months of history.

    uv run python -m app.scripts.seed_demo --reset            # replace the demo businesses (150 days, half volume)
    uv run python -m app.scripts.seed_demo --reset --days 60 --scale 0.2   # smaller and faster

Businesses (names start with "[DEMO]", organisations are flagged is_demo, so every sale is flagged too and every
forecast made on them is marked as computed on synthetic data):
  1. [DEMO] Momo & Burger Junction   quick-service outlet, recipes consume ingredients, delivery share
  2. [DEMO] Sharma General Store     kirana, not GST-registered, loose items by weight, khata (credit) customers
  3. [DEMO] Swaad Family Restaurant  casual dining, dine-in/takeaway/delivery, thalis and tandoor
  4. [DEMO] Trendz Fashion & General clothing (size variants) and accessories, GST 5%/18%, festive peaks

Everything is written through the real API (in-process, no network), so demo data passes the same validation,
permissions, idempotency, stock ledger, moving-average cost and GST logic as real data. Older bills use the
offline-replay origin, exactly like a POS replaying bills it made without a connection.

The demand model is synthetic: weekday/weekend and hourly patterns, months and weather (summer drinks, monsoon
momos and umbrellas, winter tea), festivals (Navratri: less non-veg, more kurtis; Diwali: sweets, dry fruits,
sarees), salary-week staples, price changes with elasticity, promotions with lift, and a stock simulation: suppliers
deliver on fixed days, some deliveries are late, and items run out (a lost sale, not a negative stock).

Demo logins (printed at the end): demo.<business>@example.com / Demo-Passw0rd! (owner) and
demo.<business>.cashier@example.com (cashier). Identifiers cannot collide with real ones: GSTINs use a PAN whose 4th
character is "O" (not an issued holder type), phone numbers start with 555 (not an Indian mobile range).

GST rates and HSN codes on demo products are illustrative, not tax advice.

Limitations (synthetic, and the API records "now" for these): customer credit repayments, product price-history
entries and returns are recorded on the day the seed runs.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import math
import os
import random
import sys
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

DEMO_PASSWORD = "Demo-Passw0rd!"  # noqa: S105 - published demo credential for synthetic accounts
DEMO_PREFIX = "[DEMO] "
IST = ZoneInfo("Asia/Kolkata")
NS = uuid.UUID("6f1c2d3e-0000-4000-8000-00000000d3e0")  # deterministic client ids for idempotent bills


# ------------------------------------------------------------------------------------------------ catalogue model
@dataclass
class Item:
    name: str
    category: str
    price: float  # selling price (incl. tax) at the start of the history
    cost: float  # purchase cost per stock unit
    supplier: str = ""
    unit: str = "pcs"
    tax: str | None = None
    weight: float = 1.0  # relative popularity
    tags: tuple[str, ...] = ()
    qty: tuple[float, ...] = (1,)
    recipe: dict[str, float] | None = None  # menu item: ingredient -> quantity per portion
    kind: str = "standard"  # standard | menu_item | ingredient
    sizes: tuple[str, ...] = ()  # clothing: one variant per size
    hsn: str | None = None
    base: str = ""  # for a size variant: the parent item's name


@dataclass
class Supplier:
    name: str
    days: tuple[int, ...]  # delivery weekdays (Mon=0)
    reliability: float = 0.95  # chance a delivery arrives on the planned day
    city: str = ""


@dataclass
class Business:
    key: str
    name: str
    btype: str
    city: str
    state: str
    state_code: str
    pincode: str
    gst: str  # regular | unregistered
    bills: tuple[float, float]  # weekday, weekend bills per day
    weekend: tuple[int, ...]
    hours: dict[int, float]
    lines: tuple[int, int]
    channels: dict[str, float]
    payments: dict[str, float]
    customer_share: float
    suppliers: list[Supplier]
    items: list[Item]
    ingredients: list[Item] = field(default_factory=list)
    price_changes: list[tuple[str, str, float, float | None]] = field(default_factory=list)  # date, item, price, cost
    promotions: list[dict[str, Any]] = field(default_factory=list)
    expenses: list[tuple[str, float, str]] = field(default_factory=list)  # code, amount, when
    elasticity: float = -1.0
    tables: int = 0
    customers: int = 40


def _gstin(state_code: str, n: int) -> str:
    # PAN "DEMOx####x": 4th character "O" is not an issued PAN holder type, so this can never be a real GSTIN.
    return f"{state_code}DEMO{chr(65 + n % 26)}{1000 + n:04d}D1Z{n % 10}"


def _phone(n: int) -> str:
    return f"555{n:07d}"  # 555... is not an Indian mobile number range


QSR = Business(
    key="momos",
    name="Momo & Burger Junction",
    btype="qsr",
    city="New Delhi",
    state="Delhi",
    state_code="07",
    pincode="110017",
    gst="regular",
    bills=(62, 102),
    weekend=(5, 6),
    hours={11: 1, 12: 3, 13: 3.5, 14: 2.5, 15: 1.5, 16: 1.5, 17: 2, 18: 2.5, 19: 3.5, 20: 4, 21: 3.5, 22: 2},
    lines=(1, 4),
    channels={"counter": 0.45, "takeaway": 0.25, "delivery": 0.30},
    payments={"upi": 0.58, "cash": 0.35, "card": 0.07},
    customer_share=0.25,
    elasticity=-1.2,
    suppliers=[
        Supplier("Delhi Fresh Bakers", (0, 1, 2, 3, 4, 5), 0.97, "New Delhi"),
        Supplier("Coldline Frozen Foods", (1, 4), 0.92, "Gurugram"),
        Supplier("Yamuna Dairy", (0, 2, 4), 0.96, "New Delhi"),
        Supplier("Azadpur Veg Traders", (0, 1, 2, 3, 4, 5), 0.95, "New Delhi"),
        Supplier("Ghazipur Poultry", (0, 2, 3, 4, 5), 0.93, "New Delhi"),
        Supplier("Chandni Grocery Wholesale", (0, 3), 0.94, "New Delhi"),
        Supplier("Capital Beverages", (2,), 0.95, "Noida"),
        Supplier("PackRight Supplies", (0,), 0.97, "Faridabad"),
    ],
    ingredients=[
        Item("Burger bun", "Bakery", 0, 6, "Delhi Fresh Bakers", tags=("perishable",), kind="ingredient"),
        Item("Veg patty", "Frozen", 0, 14, "Coldline Frozen Foods", kind="ingredient"),
        Item("Chicken patty", "Frozen", 0, 28, "Coldline Frozen Foods", kind="ingredient"),
        Item("Frozen fries", "Frozen", 0, 120, "Coldline Frozen Foods", unit="kg", kind="ingredient"),
        Item("Cheese slice", "Dairy", 0, 7, "Yamuna Dairy", kind="ingredient"),
        Item("Paneer", "Dairy", 0, 340, "Yamuna Dairy", unit="kg", tags=("perishable",), kind="ingredient"),
        Item(
            "Cabbage & veg mix",
            "Vegetables",
            0,
            40,
            "Azadpur Veg Traders",
            unit="kg",
            tags=("perishable",),
            kind="ingredient",
        ),
        Item("Chicken mince", "Meat", 0, 260, "Ghazipur Poultry", unit="kg", tags=("perishable",), kind="ingredient"),
        Item("Refined flour (maida)", "Grocery", 0, 38, "Chandni Grocery Wholesale", unit="kg", kind="ingredient"),
        Item("Cooking oil", "Grocery", 0, 140, "Chandni Grocery Wholesale", unit="l", kind="ingredient"),
        Item("Momo chutney & mayo", "Grocery", 0, 160, "Chandni Grocery Wholesale", unit="kg", kind="ingredient"),
        Item("Soft drink can 300ml", "Beverages", 0, 25, "Capital Beverages", kind="ingredient"),
        Item("Lemonade masala concentrate", "Beverages", 0, 220, "Capital Beverages", unit="l", kind="ingredient"),
        Item("Takeaway box", "Packaging", 0, 4, "PackRight Supplies", kind="ingredient"),
    ],
    items=[
        Item(
            "Veg Steamed Momos (8 pc)",
            "Momos",
            99,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=9,
            tags=("veg", "monsoon", "momo"),
            qty=(1, 1, 1, 2),
            recipe={
                "Refined flour (maida)": 0.08,
                "Cabbage & veg mix": 0.12,
                "Momo chutney & mayo": 0.03,
                "Takeaway box": 1,
            },
        ),
        Item(
            "Veg Fried Momos (8 pc)",
            "Momos",
            119,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=6,
            tags=("veg", "monsoon", "momo"),
            recipe={
                "Refined flour (maida)": 0.08,
                "Cabbage & veg mix": 0.12,
                "Cooking oil": 0.04,
                "Momo chutney & mayo": 0.03,
                "Takeaway box": 1,
            },
        ),
        Item(
            "Paneer Momos (8 pc)",
            "Momos",
            139,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg", "monsoon", "momo"),
            recipe={"Refined flour (maida)": 0.08, "Paneer": 0.1, "Momo chutney & mayo": 0.03, "Takeaway box": 1},
        ),
        Item(
            "Chicken Steamed Momos (8 pc)",
            "Momos",
            139,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=8,
            tags=("nonveg", "monsoon", "momo"),
            qty=(1, 1, 1, 2),
            recipe={"Refined flour (maida)": 0.08, "Chicken mince": 0.12, "Momo chutney & mayo": 0.03, "Takeaway box": 1},
        ),
        Item(
            "Chicken Fried Momos (8 pc)",
            "Momos",
            159,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("nonveg", "monsoon", "momo"),
            recipe={
                "Refined flour (maida)": 0.08,
                "Chicken mince": 0.12,
                "Cooking oil": 0.04,
                "Momo chutney & mayo": 0.03,
                "Takeaway box": 1,
            },
        ),
        Item(
            "Tandoori Momos (8 pc)",
            "Momos",
            179,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("nonveg", "momo"),
            recipe={"Refined flour (maida)": 0.08, "Chicken mince": 0.12, "Momo chutney & mayo": 0.05, "Takeaway box": 1},
        ),
        Item(
            "Aloo Tikki Burger",
            "Burgers",
            69,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=9,
            tags=("veg", "burger"),
            qty=(1, 1, 2),
            recipe={"Burger bun": 1, "Veg patty": 1, "Momo chutney & mayo": 0.02, "Takeaway box": 1},
        ),
        Item(
            "Veg Cheese Burger",
            "Burgers",
            99,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=6,
            tags=("veg", "burger"),
            recipe={"Burger bun": 1, "Veg patty": 1, "Cheese slice": 1, "Momo chutney & mayo": 0.02, "Takeaway box": 1},
        ),
        Item(
            "Chicken Burger",
            "Burgers",
            129,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=6,
            tags=("nonveg", "burger"),
            recipe={"Burger bun": 1, "Chicken patty": 1, "Momo chutney & mayo": 0.02, "Takeaway box": 1},
        ),
        Item(
            "Chicken Cheese Burger",
            "Burgers",
            149,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("nonveg", "burger"),
            recipe={"Burger bun": 1, "Chicken patty": 1, "Cheese slice": 1, "Momo chutney & mayo": 0.02, "Takeaway box": 1},
        ),
        Item(
            "French Fries",
            "Sides",
            79,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=7,
            tags=("veg",),
            recipe={"Frozen fries": 0.15, "Cooking oil": 0.03, "Takeaway box": 1},
        ),
        Item(
            "Peri Peri Fries",
            "Sides",
            99,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("veg",),
            recipe={"Frozen fries": 0.15, "Cooking oil": 0.03, "Takeaway box": 1},
        ),
        Item(
            "Hot Momo Soup",
            "Sides",
            89,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=2,
            tags=("veg", "winter"),
            recipe={"Cabbage & veg mix": 0.05, "Refined flour (maida)": 0.03},
        ),
        Item(
            "Cold Drink (300 ml)",
            "Beverages",
            50,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg", "summer"),
            recipe={"Soft drink can 300ml": 1},
        ),
        Item(
            "Masala Lemonade",
            "Beverages",
            59,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "summer"),
            recipe={"Lemonade masala concentrate": 0.06, "Takeaway box": 1},
        ),
        Item(
            "Burger + Fries + Drink Combo",
            "Combos",
            199,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg", "burger"),
            recipe={"Burger bun": 1, "Veg patty": 1, "Frozen fries": 0.12, "Soft drink can 300ml": 1, "Takeaway box": 2},
        ),
    ],
    price_changes=[
        ("2026-09-01", "French Fries", 89, None),
        ("2026-09-01", "Peri Peri Fries", 109, None),
        ("2026-10-01", "Chicken Steamed Momos (8 pc)", 149, None),
        ("2026-10-01", "Chicken Fried Momos (8 pc)", 169, None),
        ("2026-10-01", "Chicken Burger", 139, None),
    ],
    promotions=[
        {
            "name": "Monsoon Momo Weekdays (15% off momos)",
            "percent": 15,
            "tag": "momo",
            "start": "2026-07-01",
            "end": "2026-08-31",
            "days": [0, 1, 2, 3],
            "lift": 1.35,
        },
        {
            "name": "Weekday Lunch Burger Deal (10% off)",
            "percent": 10,
            "tag": "burger",
            "start": "2026-09-15",
            "end": "2026-12-31",
            "days": [0, 1, 2, 3],
            "hours": (12, 15),
            "lift": 1.25,
        },
    ],
    expenses=[
        ("rent", 85000, "monthly:1"),
        ("salaries", 132000, "monthly:last"),
        ("electricity", 21000, "monthly:8"),
        ("gas", 3400, "weekly:0"),
        ("internet", 1200, "monthly:5"),
        ("packaging", 6500, "monthly:12"),
        ("delivery_commission", 0, "delivery:3"),
        ("maintenance", 4500, "monthly:20"),
    ],
    customers=120,
)

KIRANA = Business(
    key="kirana",
    name="Sharma General Store",
    btype="kirana",
    city="Jaipur",
    state="Rajasthan",
    state_code="08",
    pincode="302018",
    gst="unregistered",
    bills=(54, 74),
    weekend=(6,),
    hours={
        7: 3,
        8: 3.5,
        9: 2.5,
        10: 1.5,
        11: 1.2,
        12: 1,
        13: 0.8,
        14: 0.8,
        15: 1,
        16: 1.5,
        17: 2.5,
        18: 3.5,
        19: 3.5,
        20: 2.5,
        21: 1,
    },
    lines=(1, 6),
    channels={"counter": 1.0},
    payments={"cash": 0.5, "upi": 0.45, "card": 0.05},
    customer_share=0.4,
    elasticity=-0.4,
    suppliers=[
        Supplier("Agarwal Wholesale Grocers", (0, 3), 0.93, "Jaipur"),
        Supplier("City FMCG Distributors", (1, 4), 0.90, "Jaipur"),
        Supplier("Saras Milk Agency", (0, 1, 2, 3, 4, 5, 6), 0.98, "Jaipur"),
        Supplier("Festive Sweets & Gifts", (0,), 0.9, "Jaipur"),
    ],
    items=[
        Item(
            "Basmati Rice 1kg",
            "Rice & Grains",
            110,
            92,
            "Agarwal Wholesale Grocers",
            weight=4,
            tags=("staple",),
            qty=(1, 1, 2),
        ),
        Item(
            "Sona Masoori Rice 5kg bag", "Rice & Grains", 320, 280, "Agarwal Wholesale Grocers", weight=2, tags=("staple",)
        ),
        Item("Whole Wheat Atta 5kg", "Atta & Flour", 245, 214, "Agarwal Wholesale Grocers", weight=4, tags=("staple",)),
        Item("Besan 500g", "Atta & Flour", 60, 48, "Agarwal Wholesale Grocers", weight=2, tags=("staple", "monsoon")),
        Item("Toor Dal 1kg", "Dal & Pulses", 165, 145, "Agarwal Wholesale Grocers", weight=4, tags=("staple",)),
        Item("Moong Dal 1kg", "Dal & Pulses", 140, 122, "Agarwal Wholesale Grocers", weight=2, tags=("staple",)),
        Item("Chana Dal 1kg", "Dal & Pulses", 105, 90, "Agarwal Wholesale Grocers", weight=2, tags=("staple",)),
        Item("Rajma 500g", "Dal & Pulses", 95, 80, "Agarwal Wholesale Grocers", weight=1.5, tags=("staple",)),
        Item(
            "Sugar (loose)",
            "Sugar & Salt",
            46,
            40,
            "Agarwal Wholesale Grocers",
            unit="kg",
            weight=5,
            tags=("staple",),
            qty=(0.5, 1, 1, 2, 5),
        ),
        Item("Iodised Salt 1kg", "Sugar & Salt", 28, 22, "Agarwal Wholesale Grocers", weight=2.5, tags=("staple",)),
        Item(
            "Refined Sunflower Oil 1L",
            "Edible Oil",
            165,
            148,
            "Agarwal Wholesale Grocers",
            weight=4,
            tags=("staple",),
            qty=(1, 1, 2),
        ),
        Item("Mustard Oil 1L", "Edible Oil", 175, 155, "Agarwal Wholesale Grocers", weight=3, tags=("staple", "winter")),
        Item("Tea 250g", "Tea & Coffee", 140, 115, "Agarwal Wholesale Grocers", weight=3, tags=("winter",)),
        Item("Turmeric Powder 100g", "Spices", 38, 30, "Agarwal Wholesale Grocers", weight=1.5),
        Item("Red Chilli Powder 100g", "Spices", 42, 33, "Agarwal Wholesale Grocers", weight=1.5),
        Item("Garam Masala 50g", "Spices", 55, 42, "Agarwal Wholesale Grocers", weight=1),
        Item("Poha 500g", "Breakfast", 45, 36, "Agarwal Wholesale Grocers", weight=2),
        Item("Glucose Biscuits", "Biscuits & Snacks", 10, 8.5, "City FMCG Distributors", weight=8, qty=(1, 2, 2, 3, 5)),
        Item("Cream Biscuits", "Biscuits & Snacks", 30, 25, "City FMCG Distributors", weight=4, qty=(1, 1, 2)),
        Item(
            "Instant Noodles",
            "Biscuits & Snacks",
            14,
            11.5,
            "City FMCG Distributors",
            weight=6,
            tags=("monsoon",),
            qty=(1, 2, 4),
        ),
        Item(
            "Potato Chips", "Biscuits & Snacks", 20, 16, "City FMCG Distributors", weight=5, tags=("summer",), qty=(1, 1, 2)
        ),
        Item("Cold Drink 750ml", "Beverages", 40, 33, "City FMCG Distributors", weight=4, tags=("summer",)),
        Item("Bath Soap", "Personal Care", 38, 31, "City FMCG Distributors", weight=4, qty=(1, 1, 3)),
        Item("Toothpaste 100g", "Personal Care", 55, 45, "City FMCG Distributors", weight=2.5),
        Item("Shampoo Sachet", "Personal Care", 2, 1.5, "City FMCG Distributors", weight=4, qty=(2, 5, 10)),
        Item("Detergent Powder 1kg", "Home Care", 110, 94, "City FMCG Distributors", weight=3),
        Item("Dishwash Bar", "Home Care", 10, 8, "City FMCG Distributors", weight=3, qty=(1, 2)),
        Item("Agarbatti", "Pooja", 30, 22, "City FMCG Distributors", weight=1.5, tags=("festival",)),
        Item(
            "Milk 500ml",
            "Dairy & Bakery",
            33,
            30,
            "Saras Milk Agency",
            weight=12,
            tags=("perishable", "morning"),
            qty=(1, 2, 2, 3),
        ),
        Item("Curd 400g", "Dairy & Bakery", 35, 30, "Saras Milk Agency", weight=3, tags=("perishable", "summer")),
        Item("Paneer 200g", "Dairy & Bakery", 90, 76, "Saras Milk Agency", weight=2, tags=("perishable",)),
        Item("Bread 400g", "Dairy & Bakery", 45, 38, "Saras Milk Agency", weight=5, tags=("perishable", "morning")),
        Item("Eggs (6)", "Dairy & Bakery", 48, 40, "Saras Milk Agency", weight=4, tags=("nonveg",)),
        Item("Soan Papdi 250g", "Sweets & Gifts", 120, 95, "Festive Sweets & Gifts", weight=0.6, tags=("festival",)),
        Item(
            "Dry Fruits Gift Box", "Sweets & Gifts", 499, 400, "Festive Sweets & Gifts", weight=0.3, tags=("festival_big",)
        ),
        Item("Diyas (12)", "Pooja", 60, 40, "Festive Sweets & Gifts", weight=0.0, tags=("diwali_only",)),
    ],
    price_changes=[
        ("2026-08-01", "Milk 500ml", 35, 32),
        ("2026-09-15", "Refined Sunflower Oil 1L", 179, 160),
        ("2026-09-15", "Mustard Oil 1L", 185, 164),
        ("2026-11-15", "Tea 250g", 150, 124),
    ],
    promotions=[
        {
            "name": "Diwali Dry Fruits 10% off",
            "percent": 10,
            "tag": "festival_big",
            "start": "2026-10-25",
            "end": "2026-11-09",
            "lift": 1.3,
        },
    ],
    expenses=[
        ("rent", 28000, "monthly:1"),
        ("salaries", 24000, "monthly:last"),
        ("electricity", 5200, "monthly:9"),
        ("transport", 900, "weekly:5"),
        ("internet", 600, "monthly:5"),
        ("maintenance", 1500, "monthly:18"),
    ],
    customers=90,
)

RESTAURANT = Business(
    key="swaad",
    name="Swaad Family Restaurant",
    btype="restaurant",
    city="Lucknow",
    state="Uttar Pradesh",
    state_code="09",
    pincode="226010",
    gst="regular",
    bills=(32, 58),
    weekend=(5, 6),
    hours={12: 2, 13: 3.5, 14: 3, 15: 1.2, 16: 0.4, 17: 0.4, 18: 0.8, 19: 2.5, 20: 4.5, 21: 4.5, 22: 2.5},
    lines=(2, 7),
    channels={"dine_in": 0.55, "takeaway": 0.2, "delivery": 0.25},
    payments={"upi": 0.45, "cash": 0.3, "card": 0.25},
    customer_share=0.3,
    elasticity=-0.8,
    tables=12,
    suppliers=[
        Supplier("Aminabad Spice & Grocery", (0, 3), 0.94, "Lucknow"),
        Supplier("Gomti Dairy Fresh", (0, 2, 4, 5), 0.96, "Lucknow"),
        Supplier("Naka Hindola Poultry", (0, 1, 2, 3, 4, 5), 0.93, "Lucknow"),
        Supplier("Dubagga Sabzi Mandi Traders", (0, 1, 2, 3, 4, 5), 0.95, "Lucknow"),
        Supplier("Awadh Beverages", (2,), 0.95, "Lucknow"),
    ],
    ingredients=[
        Item("Paneer", "Dairy", 0, 340, "Gomti Dairy Fresh", unit="kg", tags=("perishable",), kind="ingredient"),
        Item("Cream & butter", "Dairy", 0, 450, "Gomti Dairy Fresh", unit="kg", kind="ingredient"),
        Item("Milk", "Dairy", 0, 60, "Gomti Dairy Fresh", unit="l", tags=("perishable",), kind="ingredient"),
        Item("Ice cream tub", "Dairy", 0, 180, "Gomti Dairy Fresh", unit="l", kind="ingredient"),
        Item("Chicken", "Meat", 0, 240, "Naka Hindola Poultry", unit="kg", tags=("perishable",), kind="ingredient"),
        Item("Basmati rice", "Grocery", 0, 95, "Aminabad Spice & Grocery", unit="kg", kind="ingredient"),
        Item("Wheat flour & maida", "Grocery", 0, 40, "Aminabad Spice & Grocery", unit="kg", kind="ingredient"),
        Item("Dal (urad & toor)", "Grocery", 0, 120, "Aminabad Spice & Grocery", unit="kg", kind="ingredient"),
        Item("Spices & masala", "Grocery", 0, 400, "Aminabad Spice & Grocery", unit="kg", kind="ingredient"),
        Item("Cooking oil", "Grocery", 0, 140, "Aminabad Spice & Grocery", unit="l", kind="ingredient"),
        Item("Onion", "Vegetables", 0, 35, "Dubagga Sabzi Mandi Traders", unit="kg", kind="ingredient"),
        Item(
            "Tomato", "Vegetables", 0, 40, "Dubagga Sabzi Mandi Traders", unit="kg", tags=("perishable",), kind="ingredient"
        ),
        Item(
            "Mixed vegetables",
            "Vegetables",
            0,
            45,
            "Dubagga Sabzi Mandi Traders",
            unit="kg",
            tags=("perishable",),
            kind="ingredient",
        ),
        Item("Soft drink bottle", "Beverages", 0, 25, "Awadh Beverages", kind="ingredient"),
    ],
    items=[
        Item(
            "Paneer Tikka",
            "Starters",
            289,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg",),
            recipe={"Paneer": 0.2, "Onion": 0.05, "Spices & masala": 0.01, "Cream & butter": 0.02},
        ),
        Item(
            "Veg Manchurian",
            "Starters",
            219,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg",),
            recipe={"Mixed vegetables": 0.2, "Wheat flour & maida": 0.05, "Cooking oil": 0.05},
        ),
        Item(
            "Chicken Tikka",
            "Starters",
            349,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("nonveg",),
            recipe={"Chicken": 0.25, "Spices & masala": 0.01, "Onion": 0.05},
        ),
        Item(
            "Tomato Soup",
            "Starters",
            129,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=2,
            tags=("veg", "winter"),
            recipe={"Tomato": 0.15, "Cream & butter": 0.01},
        ),
        Item(
            "Paneer Butter Masala",
            "Main Course",
            299,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=7,
            tags=("veg",),
            recipe={"Paneer": 0.18, "Tomato": 0.1, "Onion": 0.06, "Cream & butter": 0.04, "Spices & masala": 0.01},
        ),
        Item(
            "Dal Makhani",
            "Main Course",
            249,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=8,
            tags=("veg",),
            recipe={"Dal (urad & toor)": 0.12, "Cream & butter": 0.04, "Tomato": 0.05},
        ),
        Item(
            "Dal Tadka",
            "Main Course",
            199,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("veg",),
            recipe={"Dal (urad & toor)": 0.12, "Onion": 0.03, "Cooking oil": 0.02},
        ),
        Item(
            "Mix Veg",
            "Main Course",
            229,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("veg",),
            recipe={"Mixed vegetables": 0.25, "Onion": 0.05, "Tomato": 0.05},
        ),
        Item(
            "Butter Chicken",
            "Main Course",
            379,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=6,
            tags=("nonveg",),
            recipe={"Chicken": 0.25, "Tomato": 0.1, "Cream & butter": 0.05, "Spices & masala": 0.01},
        ),
        Item(
            "Chicken Biryani",
            "Rice",
            329,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=7,
            tags=("nonveg",),
            recipe={"Basmati rice": 0.2, "Chicken": 0.2, "Onion": 0.06, "Spices & masala": 0.01},
        ),
        Item(
            "Veg Biryani",
            "Rice",
            259,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("veg",),
            recipe={"Basmati rice": 0.2, "Mixed vegetables": 0.12, "Onion": 0.04},
        ),
        Item(
            "Jeera Rice",
            "Rice",
            159,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=4,
            tags=("veg",),
            recipe={"Basmati rice": 0.18, "Cream & butter": 0.01},
        ),
        Item(
            "Butter Naan",
            "Breads",
            60,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=10,
            tags=("veg",),
            qty=(1, 2, 2, 3, 4),
            recipe={"Wheat flour & maida": 0.08, "Cream & butter": 0.01},
        ),
        Item(
            "Garlic Naan",
            "Breads",
            75,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg",),
            qty=(1, 2, 3),
            recipe={"Wheat flour & maida": 0.08, "Cream & butter": 0.01},
        ),
        Item(
            "Tandoori Roti",
            "Breads",
            30,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=8,
            tags=("veg",),
            qty=(2, 3, 4, 6),
            recipe={"Wheat flour & maida": 0.06},
        ),
        Item(
            "Veg Thali",
            "Thalis",
            249,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=5,
            tags=("veg", "thali"),
            recipe={"Dal (urad & toor)": 0.08, "Basmati rice": 0.12, "Mixed vegetables": 0.12, "Wheat flour & maida": 0.1},
        ),
        Item(
            "Special Thali",
            "Thalis",
            349,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "thali"),
            recipe={"Paneer": 0.1, "Dal (urad & toor)": 0.08, "Basmati rice": 0.12, "Wheat flour & maida": 0.1},
        ),
        Item(
            "Gulab Jamun (2)",
            "Desserts",
            89,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "festival"),
            recipe={"Milk": 0.1},
        ),
        Item(
            "Ice Cream",
            "Desserts",
            99,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=2,
            tags=("veg", "summer"),
            recipe={"Ice cream tub": 0.1},
        ),
        Item(
            "Masala Chaas",
            "Beverages",
            59,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "summer"),
            recipe={"Milk": 0.2},
        ),
        Item(
            "Sweet Lassi",
            "Beverages",
            79,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "summer"),
            recipe={"Milk": 0.25},
        ),
        Item(
            "Soft Drink",
            "Beverages",
            60,
            0,
            kind="menu_item",
            tax="GST_5",
            weight=3,
            tags=("veg", "summer"),
            recipe={"Soft drink bottle": 1},
        ),
    ],
    price_changes=[
        ("2026-11-01", n, p, None)
        for n, p in (
            ("Paneer Tikka", 309),
            ("Paneer Butter Masala", 319),
            ("Dal Makhani", 269),
            ("Butter Chicken", 399),
            ("Chicken Biryani", 349),
            ("Veg Thali", 269),
            ("Special Thali", 369),
        )
    ],
    promotions=[
        {
            "name": "Weekday Thali Lunch (15% off)",
            "percent": 15,
            "tag": "thali",
            "start": "2026-08-01",
            "end": "2026-10-31",
            "days": [0, 1, 2, 3],
            "hours": (12, 16),
            "lift": 1.4,
        },
    ],
    expenses=[
        ("rent", 95000, "monthly:1"),
        ("salaries", 210000, "monthly:last"),
        ("electricity", 32000, "monthly:7"),
        ("gas", 6200, "weekly:0"),
        ("internet", 1500, "monthly:5"),
        ("delivery_commission", 0, "delivery:3"),
        ("maintenance", 8000, "monthly:21"),
        ("marketing", 12000, "date:2026-10-25"),
    ],
    customers=150,
)

RETAIL = Business(
    key="trendz",
    name="Trendz Fashion & General",
    btype="retail",
    city="Ahmedabad",
    state="Gujarat",
    state_code="24",
    pincode="380009",
    gst="regular",
    bills=(11, 22),
    weekend=(5, 6),
    hours={11: 1, 12: 1.5, 13: 1.5, 14: 1.2, 15: 1.2, 16: 1.8, 17: 2.5, 18: 3, 19: 3.5, 20: 3, 21: 1.5},
    lines=(1, 4),
    channels={"counter": 1.0},
    payments={"upi": 0.5, "card": 0.3, "cash": 0.2},
    customer_share=0.6,
    elasticity=-1.4,
    suppliers=[
        Supplier("Surat Textile House", (2,), 0.9, "Surat"),
        Supplier("Ahmedabad Garments Co.", (4,), 0.93, "Ahmedabad"),
        Supplier("Mumbai Accessories Hub", (0,), 0.9, "Mumbai"),
    ],
    items=[
        Item(
            "Men's Cotton Shirt",
            "Men's Wear",
            899,
            520,
            "Ahmedabad Garments Co.",
            tax="GST_5",
            hsn="6205",
            weight=6,
            sizes=("S", "M", "L", "XL"),
            tags=("apparel",),
        ),
        Item(
            "Men's Denim Jeans",
            "Men's Wear",
            1299,
            760,
            "Ahmedabad Garments Co.",
            tax="GST_5",
            hsn="6203",
            weight=5,
            sizes=("30", "32", "34", "36"),
            tags=("apparel",),
        ),
        Item(
            "Men's Sherwani",
            "Men's Wear",
            5999,
            3600,
            "Surat Textile House",
            tax="GST_18",
            hsn="6203",
            weight=0.4,
            sizes=("M", "L", "XL"),
            tags=("apparel", "wedding"),
        ),
        Item(
            "Women's Kurti",
            "Women's Wear",
            799,
            430,
            "Surat Textile House",
            tax="GST_5",
            hsn="6204",
            weight=7,
            sizes=("S", "M", "L", "XL"),
            tags=("apparel", "navratri"),
        ),
        Item(
            "Festive Saree",
            "Women's Wear",
            2199,
            1350,
            "Surat Textile House",
            tax="GST_5",
            hsn="5407",
            weight=2,
            tags=("apparel", "festival_big", "wedding"),
        ),
        Item(
            "Leggings",
            "Women's Wear",
            299,
            150,
            "Ahmedabad Garments Co.",
            tax="GST_5",
            hsn="6104",
            weight=4,
            tags=("apparel",),
            qty=(1, 1, 2),
        ),
        Item(
            "Kids T-shirt",
            "Kids",
            349,
            180,
            "Ahmedabad Garments Co.",
            tax="GST_5",
            hsn="6109",
            weight=4,
            sizes=("2-3Y", "4-5Y", "6-7Y"),
            tags=("apparel",),
        ),
        Item(
            "Socks (3 pairs)",
            "Accessories",
            199,
            95,
            "Mumbai Accessories Hub",
            tax="GST_5",
            hsn="6115",
            weight=3,
            qty=(1, 1, 2),
        ),
        Item(
            "Handbag",
            "Accessories",
            999,
            550,
            "Mumbai Accessories Hub",
            tax="GST_18",
            hsn="4202",
            weight=2.5,
            tags=("festival",),
        ),
        Item(
            "Leather Wallet",
            "Accessories",
            499,
            240,
            "Mumbai Accessories Hub",
            tax="GST_18",
            hsn="4202",
            weight=2.5,
            tags=("festival",),
        ),
        Item("Leather Belt", "Accessories", 399, 180, "Mumbai Accessories Hub", tax="GST_18", hsn="4203", weight=2.5),
        Item(
            "Perfume 100ml",
            "Accessories",
            599,
            320,
            "Mumbai Accessories Hub",
            tax="GST_18",
            hsn="3303",
            weight=2,
            tags=("festival",),
        ),
        Item(
            "Umbrella",
            "General",
            449,
            260,
            "Mumbai Accessories Hub",
            tax="GST_5",
            hsn="6601",
            weight=0.6,
            tags=("monsoon_big",),
        ),
        Item(
            "School Backpack",
            "General",
            899,
            500,
            "Mumbai Accessories Hub",
            tax="GST_18",
            hsn="4202",
            weight=1,
            tags=("school",),
        ),
        Item("Steel Water Bottle", "General", 349, 180, "Mumbai Accessories Hub", tax="GST_18", hsn="7323", weight=2),
        Item(
            "Bangles Set",
            "Accessories",
            149,
            70,
            "Surat Textile House",
            tax="GST_3",
            hsn="7117",
            weight=2,
            tags=("navratri", "festival"),
        ),
    ],
    price_changes=[
        ("2026-10-01", n, p, None) for n, p in (("Women's Kurti", 849), ("Festive Saree", 2399), ("Men's Cotton Shirt", 949))
    ],
    promotions=[
        {
            "name": "End of Season Sale (25% off apparel)",
            "percent": 25,
            "tag": "apparel",
            "start": "2026-07-10",
            "end": "2026-07-31",
            "lift": 1.8,
        },
        {
            "name": "Navratri Kurti Offer (10% off)",
            "percent": 10,
            "tag": "navratri",
            "start": "2026-10-08",
            "end": "2026-10-19",
            "lift": 1.2,
        },
    ],
    expenses=[
        ("rent", 65000, "monthly:1"),
        ("salaries", 48000, "monthly:last"),
        ("electricity", 9500, "monthly:6"),
        ("internet", 900, "monthly:5"),
        ("marketing", 15000, "date:2026-09-28"),
        ("marketing", 8000, "date:2026-11-18"),
        ("payment_fees", 0, "card:2"),
        ("maintenance", 2500, "monthly:15"),
    ],
    customers=220,
)

BUSINESSES = [QSR, KIRANA, RESTAURANT, RETAIL]

# Approximate 2026 dates of festivals in North/West India: synthetic demo calendar, not a reference.
EVENTS = [
    ("Independence Day", "public_holiday", "2026-08-15", "2026-08-15"),
    ("Raksha Bandhan", "festival", "2026-08-28", "2026-08-28"),
    ("Janmashtami", "festival", "2026-09-04", "2026-09-04"),
    ("Ganesh Chaturthi", "festival", "2026-09-14", "2026-09-14"),
    ("Navratri", "festival", "2026-10-11", "2026-10-19"),
    ("Dussehra", "festival", "2026-10-20", "2026-10-20"),
    ("Diwali shopping season", "festival", "2026-10-28", "2026-11-07"),
    ("Diwali", "festival", "2026-11-08", "2026-11-08"),
    ("Wedding season", "wedding_season", "2026-11-20", "2026-12-12"),
]
FIRST_NAMES = [
    "Aarav",
    "Vivaan",
    "Aditya",
    "Ishaan",
    "Rohan",
    "Arjun",
    "Kabir",
    "Rahul",
    "Amit",
    "Sanjay",
    "Priya",
    "Ananya",
    "Diya",
    "Isha",
    "Kavya",
    "Neha",
    "Pooja",
    "Riya",
    "Sneha",
    "Meera",
    "Sunita",
    "Geeta",
    "Ramesh",
    "Suresh",
    "Mahesh",
    "Deepak",
    "Vikas",
    "Anil",
    "Kiran",
    "Lakshmi",
]
LAST_NAMES = [
    "Sharma",
    "Verma",
    "Gupta",
    "Agarwal",
    "Singh",
    "Yadav",
    "Patel",
    "Shah",
    "Mehta",
    "Jain",
    "Mishra",
    "Pandey",
    "Tiwari",
    "Saxena",
    "Kapoor",
    "Khanna",
    "Joshi",
    "Desai",
    "Rao",
    "Nair",
]


def d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def money(x: float | Decimal) -> str:
    return str(Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP))


# ------------------------------------------------------------------------------------------------ demand model
def season_factor(b: Business, it: Item, day: dt.date) -> float:
    f = 1.0
    m = day.month
    tags = set(it.tags)
    if "summer" in tags:
        f *= {5: 1.5, 6: 1.45, 7: 1.15, 8: 1.05, 9: 1.0, 10: 0.85, 11: 0.65, 12: 0.55}.get(m, 1.0)
    if "winter" in tags:
        f *= {6: 0.6, 7: 0.65, 8: 0.7, 9: 0.8, 10: 0.95, 11: 1.3, 12: 1.6}.get(m, 1.0)
    if "monsoon" in tags and m in (7, 8):
        f *= 1.3
    if "monsoon_big" in tags:
        f *= 4.0 if m in (7, 8) else 1.4 if m in (6, 9) else 0.3
    if "school" in tags:
        f *= 2.5 if (m == 6 or (m == 7 and day.day <= 15)) else 0.7
    navratri = d("2026-10-11") <= day <= d("2026-10-19")
    diwali = d("2026-10-25") <= day <= d("2026-11-09")
    if navratri and "nonveg" in tags:
        f *= 0.35
    if navratri and "navratri" in tags:
        f *= 2.8
    if navratri and "veg" in tags and b.btype in ("qsr", "restaurant"):
        f *= 1.1
    if diwali and "festival" in tags:
        f *= 2.5
    if diwali and "festival_big" in tags:
        f *= 6.0
    if "festival_big" in tags and d("2026-08-22") <= day <= d("2026-08-28"):
        f *= 2.0  # Raksha Bandhan
    if "diwali_only" in tags:
        return 6.0 if diwali else 0.0
    if "wedding" in tags and d("2026-11-15") <= day <= d("2026-12-12"):
        f *= 3.0
    if "staple" in tags and day.day <= 7:
        f *= 1.3  # salary week
    if "morning" in tags:
        f *= 1.0
    return f


def day_factor(b: Business, day: dt.date, rain: bool) -> float:
    f = 1.0
    if b.btype == "retail":
        if d("2026-10-08") <= day <= d("2026-10-20"):
            f *= 2.2
        if d("2026-10-28") <= day <= d("2026-11-08"):
            f *= 2.6
        if d("2026-11-20") <= day <= d("2026-12-12"):
            f *= 1.4
        if d("2026-08-22") <= day <= d("2026-08-28"):
            f *= 1.3
        if d("2026-07-10") <= day <= d("2026-07-31"):
            f *= 1.5  # end of season sale footfall
    if b.btype == "kirana":
        if day.day <= 7:
            f *= 1.15
        if d("2026-10-28") <= day <= d("2026-11-07"):
            f *= 1.35
    if b.btype in ("qsr", "restaurant"):
        if day == d("2026-11-08"):
            f *= 0.55  # Diwali night: families eat at home
        if day in (d("2026-08-15"), d("2026-10-20"), d("2026-11-09"), d("2026-11-10")):
            f *= 1.25
        if b.btype == "restaurant" and d("2026-11-20") <= day <= d("2026-12-12"):
            f *= 1.12
    if rain:
        f *= 0.9 if b.btype != "qsr" else 1.0
    return f


@dataclass
class Sim:
    b: Business
    items: list[Item]  # sellable items (size variants expanded)
    rng: random.Random
    prices: dict[str, float]
    costs: dict[str, float]
    stock: dict[str, float]
    avg_use: dict[str, float]
    pending: list[tuple[dt.date, str, dict[str, float]]] = field(default_factory=list)  # due date, supplier, qty
    demand_today: dict[str, float] = field(default_factory=lambda: defaultdict(float))  # wanted, sold or not
    lost: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    sold_units: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def consumption(self, it: Item, qty: float) -> dict[str, float]:
        if it.kind == "menu_item":
            return {k: v * qty for k, v in (it.recipe or {}).items()}
        return {it.name: qty}

    def available(self, need: dict[str, float]) -> bool:
        return all(self.stock.get(k, math.inf) >= v - 1e-9 for k, v in need.items())

    def take(self, need: dict[str, float]) -> None:
        for k, v in need.items():
            if k in self.stock:
                self.stock[k] -= v


def promo_for(b: Business, it: Item, when: dt.datetime) -> dict | None:
    for p in b.promotions:
        if p["tag"] not in it.tags:
            continue
        if not d(p["start"]) <= when.date() <= d(p["end"]):
            continue
        if "days" in p and when.weekday() not in p["days"]:
            continue
        if "hours" in p and not p["hours"][0] <= when.hour < p["hours"][1]:
            continue
        return p
    return None


def plan_day(sim: Sim, day: dt.date, scale: float, until_hour: int | None) -> list[dict]:
    """The bills of one day: time, channel, payment, customer flag, and lines (item, qty, price, promotion)."""
    b, rng = sim.b, sim.rng
    rain = day.month in (7, 8) and rng.random() < 0.35
    base = b.bills[1] if day.weekday() in b.weekend else b.bills[0]
    if b.btype == "kirana" and day.weekday() == 5:
        base *= 1.1
    mean = base * day_factor(b, day, rain) * scale * rng.lognormvariate(0, 0.12)
    n = max(1 if mean >= 3 else 0, round(rng.gauss(mean, math.sqrt(max(mean, 1)))))  # an open shop sells something
    hours = [h for h in b.hours if until_hour is None or h < until_hour]
    if not hours:
        return []
    weights = [b.hours[h] for h in hours]
    bills: list[dict[str, Any]] = []
    for _ in range(n):
        h = rng.choices(hours, weights)[0]
        when = dt.datetime.combine(day, dt.time(h, rng.randrange(60), rng.randrange(60)), IST)
        k = rng.randint(*b.lines)
        lines: dict[str, dict] = {}
        item_w = []
        for it in sim.items:
            w = it.weight * season_factor(b, it, day)
            if "morning" in it.tags and h <= 10:
                w *= 3
            change = sim.prices[it.name] / it.price - 1 if it.price else 0
            w *= max(0.2, 1 + b.elasticity * change)
            p = promo_for(b, it, when)
            if p:
                w *= p["lift"]
            if rain and "momo" in it.tags:
                w *= 1.4
            item_w.append(w)
        if not any(item_w):
            continue
        for it in rng.choices(sim.items, item_w, k=k):
            if it.name in lines:
                continue
            qty = rng.choice(it.qty)
            need = sim.consumption(it, qty)
            for key, v in need.items():
                sim.demand_today[key] += v
            if not sim.available(need):
                sim.lost[it.name] += 1  # out of stock: the customer leaves without it
                continue
            sim.take(need)
            sim.sold_units[it.name] += qty
            p = promo_for(b, it, when)
            lines[it.name] = {"item": it, "qty": qty, "price": sim.prices[it.name], "promo": p}
        if not lines:
            continue
        channel = rng.choices(list(b.channels), list(b.channels.values()))[0]
        if rain and b.btype == "qsr" and rng.random() < 0.3:
            channel = "delivery"
        bills.append(
            {
                "when": when,
                "lines": list(lines.values()),
                "channel": channel,
                "payment": rng.choices(list(b.payments), list(b.payments.values()))[0],
                "customer": rng.random() < b.customer_share,
            }
        )
    bills.sort(key=lambda x: x["when"])
    return bills


# ------------------------------------------------------------------------------------------------ API driver
class Api:
    def __init__(self, client: Any, token: str, org_id: str | None = None, store_id: str | None = None):
        self.c, self.token, self.org_id, self.store_id = client, token, org_id, store_id
        self.calls = 0

    def headers(self) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}"}
        if self.org_id:
            h["X-Org-Id"] = self.org_id
        if self.store_id:
            h["X-Store-Id"] = self.store_id
        return h

    def call(self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200, 201, 202), **kw: Any) -> Any:
        self.calls += 1
        r = self.c.request(method, f"/api/v1{path}", json=body, headers=self.headers(), **kw)
        if r.status_code not in ok:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    def get(self, path: str, **kw: Any) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.call("POST", path, body, **kw)


def _size_shares(n: int) -> list[float]:
    w = [1 + min(i, n - 1 - i) for i in range(n)]  # middle sizes sell most
    return [x / sum(w) for x in w]


def build_business(
    client: Any,
    b: Business,
    days: int,
    scale: float,
    seed: int,
    today: dt.date,
    now: dt.datetime,
    intelligence: bool,
    log: Any,
) -> dict:
    rng = random.Random(f"{seed}-{b.key}")
    t0 = time.perf_counter()
    owner_email = f"demo.{b.key}@example.com"
    r = client.post(
        "/api/v1/auth/register",
        json={"full_name": f"Demo owner ({b.name})", "email": owner_email, "password": DEMO_PASSWORD},
    )
    if r.status_code != 201:
        raise RuntimeError(f"register {owner_email}: {r.status_code} {r.text[:300]} (run with --reset?)")
    body = {
        "name": DEMO_PREFIX + b.name,
        "business_type": b.btype,
        "state": b.state,
        "state_code": b.state_code,
        "city": b.city,
        "pincode": b.pincode,
        "gst_status": b.gst,
        "is_demo": True,
        "phone": _phone(1000 + len(b.key)),
    }
    if b.gst == "regular":
        body["gstin"] = _gstin(b.state_code, len(b.key))
    r = client.post("/api/v1/orgs", json=body, headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    if r.status_code != 201:
        raise RuntimeError(f"create {b.name}: {r.status_code} {r.text[:300]}")
    org = r.json()
    api = Api(client, org["access_token"], org["org"]["id"], org["store"]["id"])
    api.post(
        "/members",
        {
            "email": f"demo.{b.key}.cashier@example.com",
            "full_name": f"Demo cashier ({b.name})",
            "role_code": "cashier",
            "temporary_password": DEMO_PASSWORD,
        },
    )

    # suppliers, categories, products, recipes
    sup_ids = {}
    for i, s in enumerate(b.suppliers):
        body = {
            "name": s.name,
            "city": s.city or b.city,
            "state": b.state,
            "phone": _phone(2000 + i * 7 + len(b.key)),
            "lead_time_days": 1,
        }
        if b.gst == "regular":
            body["gstin"] = _gstin(b.state_code, 100 + i)
        sup_ids[s.name] = api.post("/suppliers", body)["id"]
    cat_ids: dict[str, str] = {c["name"]: c["id"] for c in api.get("/categories")}  # defaults for the business type
    for it in b.ingredients + b.items:
        if it.category not in cat_ids:
            cat_ids[it.category] = api.post("/categories", {"name": it.category})["id"]
    product_ids: dict[str, str] = {}  # item name -> product id; a size variant is its own item "<name> (<size>)"
    sellable: list[Item] = []
    for n, it in enumerate(b.ingredients + b.items):
        body = {
            "name": it.name,
            "category_id": cat_ids[it.category],
            "unit_code": it.unit,
            "selling_price": money(it.price),
            "product_type": it.kind if not it.sizes else "variant_parent",
            "sku": f"{b.key[:3].upper()}{n:03d}",
            "tax_rate_code": it.tax if b.gst == "regular" else None,
        }
        if it.kind != "menu_item":
            body["standard_cost"] = money(it.cost)
        if it.supplier:
            body["preferred_supplier_id"] = sup_ids[it.supplier]
        if it.hsn:
            body["hsn_code"] = it.hsn
        if "perishable" in it.tags:
            body["is_perishable"] = True
        if it.kind == "standard" and not it.sizes:
            body["generate_barcode"] = True
        p = api.post("/products", body)
        product_ids[it.name] = p["id"]
        if it.sizes:
            variants = api.post(
                f"/products/{p['id']}/variants", {"attributes": {"Size": list(it.sizes)}, "selling_price": money(it.price)}
            )
            by_size = {v["variant_attributes"]["Size"]: v["id"] for v in variants}
            for size, share in zip(it.sizes, _size_shares(len(it.sizes)), strict=True):
                v = dataclasses.replace(it, name=f"{it.name} ({size})", weight=it.weight * share, sizes=(), base=it.name)
                product_ids[v.name] = by_size[size]
                sellable.append(v)
        elif it.kind != "ingredient":
            sellable.append(it)
    for it in b.items:
        if it.recipe:
            api.post(
                "/recipes",
                {
                    "product_id": product_ids[it.name],
                    "items": [
                        {
                            "ingredient_id": product_ids[k],
                            "qty": str(v),
                            "unit_code": next(i.unit for i in b.ingredients if i.name == k),
                        }
                        for k, v in it.recipe.items()
                    ],
                },
            )
    if b.tables:
        for t in range(1, b.tables + 1):
            api.post(
                "/restaurant/tables",
                {"name": f"T{t}", "area": "Family hall" if t <= 8 else "AC section", "seats": 4 if t % 3 else 6},
            )
    for name, etype, ev_start, ev_end in EVENTS:
        if d(ev_end) >= today - dt.timedelta(days=days):
            api.post(
                "/events",
                {
                    "name": name,
                    "event_type": etype,
                    "start_date": ev_start,
                    "end_date": ev_end,
                    "notes": "Synthetic demo calendar; dates approximate.",
                },
            )
    promo_ids = {}
    for p in b.promotions:
        if d(p["end"]) < today - dt.timedelta(days=days):
            continue
        body = {
            "name": p["name"],
            "kind": "percent_off",
            "rules": {"percent": p["percent"], "tag": p["tag"]},
            "starts_on": p["start"],
            "ends_on": p["end"],
        }
        if "days" in p:
            body["days_of_week"] = p["days"]
        if "hours" in p:
            body["start_hour"], body["end_hour"] = p["hours"]
        promo = api.post("/promotions", body)
        api.post(f"/promotions/{promo['id']}/status", {"status": "active"})
        promo_ids[p["name"]] = promo["id"]
    customers = []
    for i in range(int(b.customers * max(scale, 0.2))):
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        customers.append(
            api.post(
                "/customers",
                {
                    "name": name,
                    "phone": _phone(30000 + i * 13 + len(b.key) * 1000),
                    "marketing_consent": rng.random() < 0.4,
                    "tags": ["demo"],
                },
            )
        )
    cat_codes = {c["code"]: c["id"] for c in api.get("/expenses/categories")}

    # simulation state
    start = today - dt.timedelta(days=days)
    stock_items = b.ingredients + [i for i in sellable if i.kind == "standard"]
    sim = Sim(
        b,
        sellable,
        rng,
        prices={i.name: float(i.price) for i in sellable},
        costs={i.name: i.cost for i in stock_items},
        stock={i.name: 0.0 for i in stock_items},
        avg_use={},
    )
    # expected daily use from a dry run with unlimited stock
    probe = Sim(b, sellable, random.Random(seed), dict(sim.prices), dict(sim.costs), {}, {})
    probe_days = [start + dt.timedelta(days=k) for k in range(14)]
    for day in probe_days:
        plan_day(probe, day, scale, None)
    for it in stock_items:
        sim.avg_use[it.name] = max(probe.demand_today.get(it.name, 0) / len(probe_days), 0.05)
    stock_by_name = {i.name: i for i in stock_items}
    item_names = {product_ids[i.name]: i.name for i in stock_items}
    owed: dict[str, float] = defaultdict(float)  # supplier -> invoiced, not yet paid
    by_supplier = defaultdict(list)
    for it in stock_items:
        by_supplier[it.supplier].append(it)
    changes = sorted(b.price_changes)
    names_of = {base: [i.name for i in sellable if (i.base or i.name) == base] for _, base, _, _ in changes}
    revenue_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    stats: dict[str, float] = {"bills": 0, "grns": 0, "expenses": 0, "lost_sales": 0}
    recent_sales: list[dict] = []
    outage = (d("2026-09-21"), d("2026-09-27"))  # the grocery wholesaler's truck strike: a real stockout

    def gap(s: Supplier, day: dt.date) -> int:
        for k in range(1, 8):
            if (day + dt.timedelta(days=k)).weekday() in s.days:
                return k
        return 7

    def unit_round(it: Item, q: float) -> float:
        if it.unit in ("kg", "l"):
            return math.ceil(q * 2) / 2
        return float(math.ceil(q))

    def deliver(day: dt.date, supplier: str, qtys: dict[str, float]) -> None:
        items = []
        for name, q in qtys.items():
            if q <= 0:
                continue
            drift = 1 + 0.0002 * (day - start).days  # slow inflation
            cost = sim.costs[name] * drift * rng.uniform(0.97, 1.03)
            items.append({"product_id": product_ids[name], "qty": str(q), "unit_cost": money(cost)})
            sim.stock[name] += q
        if not items:
            return
        when = dt.datetime.combine(day, dt.time(7 if b.btype == "kirana" else 9, rng.randrange(40)), IST)
        seq = int(stats["grns"]) + 1  # a late delivery can arrive on the same day as the next one: keys must differ
        invoice_no = f"{supplier[:3].upper()}/{day:%y%m%d}/{seq}"
        grn = api.post(
            "/procurement/grns",
            {
                "supplier_id": sup_ids[supplier],
                "received_at": when.isoformat(),
                "supplier_invoice_no": invoice_no,
                "items": items,
                "client_txn_id": f"seed-grn-{uuid.uuid5(NS, f'{b.key}-{seq}')}",
            },
        )
        stats["grns"] = seq
        # the supplier's invoice for the delivery (GST-registered buyers get tax shown; the kirana's prices are gross)
        lines, total = [], Decimal(0)
        for item in items:
            it = stock_by_name[item_names[item["product_id"]]]
            pct = Decimal(0) if b.gst != "regular" else Decimal((it.tax or "GST_5").split("_")[1])
            line = (Decimal(item["qty"]) * Decimal(item["unit_cost"])).quantize(Decimal("0.01"), ROUND_HALF_UP)
            total += line + (line * pct / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
            lines.append(
                {
                    "product_id": item["product_id"],
                    "description": it.name,
                    "qty": item["qty"],
                    "rate": item["unit_cost"],
                    "tax_rate_pct": str(pct),
                }
            )
        api.post(
            "/procurement/invoices",
            {
                "supplier_id": sup_ids[supplier],
                "invoice_no": invoice_no,
                "invoice_date": day.isoformat(),
                "grn_id": grn["id"],
                "total": money(total),
                "items": lines,
            },
        )
        owed[supplier] += float(total)

    def pay_suppliers(day: dt.date) -> None:
        for supplier, amount in owed.items():
            if amount > 0:
                api.post(
                    f"/suppliers/{sup_ids[supplier]}/payments",
                    {
                        "amount": money(amount),
                        "method": "bank_transfer" if amount > 20000 else rng.choice(("upi", "cash")),
                        "paid_on": day.isoformat(),
                        "reference": f"Weekly settlement {day:%d %b}",
                    },
                )
                owed[supplier] = 0.0

    def order(day: dt.date, initial: bool = False) -> None:
        for s in b.suppliers:
            if not initial and day.weekday() not in s.days:
                continue
            if s.name == "Agarwal Wholesale Grocers" and outage[0] <= day <= outage[1]:
                continue
            cover = gap(s, day) + (1 if any("perishable" in i.tags for i in by_supplier[s.name]) else 3)
            qtys = {}
            for it in by_supplier[s.name]:
                target = sim.avg_use[it.name] * (cover + (4 if initial else 0)) * 1.25 + 1  # safety stock
                need = target - sim.stock[it.name] - sum(q.get(it.name, 0) for due, sup, q in sim.pending if sup == s.name)
                if need > sim.avg_use[it.name] * 0.5 or (sim.stock[it.name] <= 0 and need > 0):
                    qtys[it.name] = unit_round(it, need)
            if not qtys:
                continue
            if not initial and rng.random() > s.reliability:
                sim.pending.append((day + dt.timedelta(days=rng.randint(1, 3)), s.name, qtys))  # late delivery
            else:
                deliver(day, s.name, qtys)

    def expense(day: dt.date, code: str, amount: float, note: str) -> None:
        if amount <= 0:
            return
        api.post(
            "/expenses",
            {
                "category_id": cat_codes[code],
                "amount": money(amount),
                "expense_date": day.isoformat(),
                "payment_method": "bank_transfer" if amount > 20000 else "upi",
                "notes": note,
                "client_txn_id": f"seed-exp-{uuid.uuid5(NS, f'{b.key}{day}{code}{note}')}",
            },
            ok=(200, 201, 422),
        )
        stats["expenses"] += 1

    def sell(bill: dict, idx: int) -> None:
        when: dt.datetime = bill["when"]
        lines, gross = [], Decimal(0)
        for ln in bill["lines"]:
            it: Item = ln["item"]
            pid = product_ids[it.name]
            price = Decimal(money(ln["price"]))
            qty = Decimal(str(ln["qty"]))
            line = {"product_id": pid, "qty": str(qty), "unit_price": str(price)}
            amount = price * qty
            if ln["promo"]:
                disc = (amount * Decimal(ln["promo"]["percent"]) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
                line["discount_amount"] = str(disc)
                line["promotion_id"] = promo_ids[ln["promo"]["name"]]
                amount -= disc
            gross += amount
            lines.append(line)
        total = gross.quantize(Decimal("1"), ROUND_HALF_UP)
        method = bill["payment"]
        body: dict[str, Any] = {
            "client_txn_id": f"seed-{uuid.uuid5(NS, f'{b.key}-{when.isoformat()}-{idx}')}",
            "lines": lines,
            "channel": bill["channel"],
            "sold_at": when.isoformat(),
            # history is replayed now, like a POS uploading bills it made offline; only today's bills are "online"
            "origin": "online" if now - when < dt.timedelta(hours=20) else "device_offline",
        }
        if bill["customer"] and customers:
            cust = customers[min(int(rng.paretovariate(1.2)) - 1, len(customers) - 1)]
            body["customer_id"] = cust["id"]
            if b.btype == "kirana" and (today - when.date()).days <= 45 and rng.random() < 0.15:
                method = "credit"  # khata: settled later
        if total > 0:
            body["payments"] = [{"method": method, "amount": str(total)}]
        r = api.c.post("/api/v1/sales", json=body, headers=api.headers())
        api.calls += 1
        if r.status_code == 422 and r.json()["error"]["code"] == "payment_mismatch":  # rounding: trust the server
            body["payments"][0]["amount"] = r.json()["error"]["details"]["grand_total"]
            r = api.c.post("/api/v1/sales", json=body, headers=api.headers())
        if r.status_code not in (200, 201):
            raise RuntimeError(f"sale {when}: {r.status_code} {r.text[:400]}")
        sale = r.json()
        stats["bills"] += 1
        revenue_by_month[(when.year, when.month)][bill["channel"]] += float(sale["grand_total"])
        if method == "card":
            revenue_by_month[(when.year, when.month)]["card"] += float(sale["grand_total"])
        if (today - when.date()).days <= 7:
            recent_sales.append(sale)

    # ---- day by day
    order(start - dt.timedelta(days=1), initial=True)  # opening stock arrives the evening before the first day
    for k in range(days + 1):
        day = start + dt.timedelta(days=k)
        for when_s, base, price, cost in changes:
            if d(when_s) == day:
                for name in names_of[base]:
                    sim.prices[name] = price
                    if cost:
                        sim.costs[name] = cost
        due = [p for p in sim.pending if p[0] <= day]
        sim.pending = [p for p in sim.pending if p[0] > day]
        for _, supplier, qtys in due:
            deliver(day, supplier, qtys)
        if k:
            order(day)
        if day.weekday() == 5 and day != today:
            pay_suppliers(day)
        sim.demand_today.clear()
        until = now.hour if day == today else None
        for idx, bill in enumerate(plan_day(sim, day, scale, until)):
            sell(bill, idx)
        if day != today:  # the owner's sense of a normal day: demand, including what could not be sold
            for name in sim.avg_use:
                sim.avg_use[name] = max(0.85 * sim.avg_use[name] + 0.15 * sim.demand_today.get(name, 0), 0.05)
        for code, amount, when in b.expenses:
            kind, _, arg = when.partition(":")
            last = (day + dt.timedelta(days=1)).day == 1
            if kind == "monthly" and ((arg == "last" and last) or (arg.isdigit() and day.day == int(arg))):
                factor = 1.25 if code == "electricity" and day.month in (5, 6, 7) else 1.0
                expense(day, code, amount * factor * rng.uniform(0.97, 1.03), f"{code} {day:%b %Y}")
            elif kind == "weekly" and day.weekday() == int(arg):
                expense(day, code, amount * rng.uniform(0.9, 1.1), f"{code} week of {day:%d %b}")
            elif kind == "date" and day == d(arg):
                expense(day, code, amount, f"{code} campaign")
            elif kind in ("delivery", "card") and day.day == int(arg):
                prev = day.replace(day=1) - dt.timedelta(days=1)
                prev_rev = revenue_by_month[(prev.year, prev.month)]["delivery" if kind == "delivery" else "card"]
                rate = 0.22 if kind == "delivery" else 0.018
                expense(
                    day,
                    "delivery_commission" if kind == "delivery" else "payment_fees",
                    prev_rev * rate,
                    f"{'platform commission' if kind == 'delivery' else 'card fees'} {prev:%b %Y}",
                )
        if k % 30 == 0:
            log(f"  {b.name}: {day} ({stats['bills']} bills so far)")
    stats["lost_sales"] = sum(sim.lost.values())

    # ---- today: current prices, khata repayments, a few returns, an open purchase order
    for _, base, price, _ in changes:
        for pid in {product_ids[base], *(product_ids[n] for n in names_of[base])}:
            api.call("PATCH", f"/products/{pid}", {"selling_price": money(price)})
    if b.btype == "kirana":
        for cust in api.get("/customers", params={"limit": 500})["items"]:
            bal = Decimal(str(cust.get("credit_balance") or "0"))
            if bal > 0 and rng.random() < 0.6:
                api.post(
                    f"/customers/{cust['id']}/credit-payments",
                    {
                        "amount": money(bal * Decimal(rng.choice(("0.5", "1")))),
                        "method": rng.choice(("cash", "upi")),
                        "note": "Khata payment (demo)",
                    },
                )
    if b.btype == "retail":
        for sale in recent_sales[: max(1, len(recent_sales) // 30)]:
            full = api.get(f"/sales/{sale['id']}")
            item = full["items"][0]
            api.post(
                f"/sales/{sale['id']}/returns",
                {
                    "client_txn_id": f"seed-ret-{sale['id']}",
                    "reason": "Size exchange",
                    "restock": True,
                    "lines": [{"sale_item_id": item["id"], "qty": "1"}],
                },
            )
    first = b.suppliers[0]
    po_items = [
        {
            "product_id": product_ids[i.name],
            "qty": str(unit_round(i, sim.avg_use[i.name] * 5)),
            "unit_price": money(sim.costs[i.name]),
        }
        for i in by_supplier[first.name][:5]
    ]
    if po_items:
        api.post(
            "/procurement/orders",
            {"supplier_id": sup_ids[first.name], "items": po_items, "submit": True, "notes": "Next regular order (demo)"},
        )

    if intelligence:
        steps: tuple[tuple[str, dict[str, Any] | None], ...] = (
            ("/intelligence/data-quality/run", None),
            ("/intelligence/forecasts", {"horizon_days": 30, "wait": True}),
            ("/intelligence/recommendations/generate", None),
        )
        for path, payload in steps:
            try:
                api.post(path, payload)
            except RuntimeError as e:
                log(f"  {b.name}: {path} skipped ({e})")
    stats["seconds"] = round(time.perf_counter() - t0, 1)
    stats["api_calls"] = api.calls
    return {
        "business": DEMO_PREFIX + b.name,
        "owner": owner_email,
        "cashier": f"demo.{b.key}.cashier@example.com",
        "org_id": api.org_id,
        **stats,
    }


# ------------------------------------------------------------------------------------------------ reset
def demo_org_ids(admin: Engine) -> list[str]:
    with admin.connect() as c:
        rows = c.execute(text("SELECT id FROM organisations WHERE is_demo AND starts_with(name, :p)"), {"p": DEMO_PREFIX})
        return [str(x) for x in rows.scalars()]


DEMO_USERS = "SELECT id FROM users WHERE email LIKE 'demo.%@example.com'"


def reset(admin: Engine) -> int:
    """Delete the demo businesses and demo accounts. The application can never delete ledger rows; this maintenance
    step turns triggers off for its own transaction (session_replication_role), so it needs the database owner
    (DATABASE_ADMIN_URL), and it touches only organisations flagged is_demo whose name starts with "[DEMO] "."""
    orgs = demo_org_ids(admin)
    with admin.begin() as c:
        c.execute(text("SET LOCAL session_replication_role = replica"))
        users = [str(u) for u in c.execute(text(DEMO_USERS)).scalars()]
        tables = (
            c.execute(
                text(
                    "SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t "
                    "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                    "WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND t.table_type = 'BASE TABLE'"
                )
            )
            .scalars()
            .all()
        )
        if orgs:
            for t in tables:
                c.execute(text(f'DELETE FROM "{t}" WHERE org_id = ANY(CAST(:o AS uuid[]))'), {"o": orgs})  # noqa: S608 - names from the catalogue
            c.execute(text("DELETE FROM organisations WHERE id = ANY(CAST(:o AS uuid[]))"), {"o": orgs})
        if users:
            refs = c.execute(
                text(
                    """SELECT ch.relname, a.attname FROM pg_constraint con
                   JOIN pg_class ch ON ch.oid = con.conrelid JOIN pg_class pa ON pa.oid = con.confrelid
                   JOIN pg_attribute a ON a.attrelid = ch.oid AND a.attnum = con.conkey[1]
                   WHERE con.contype = 'f' AND pa.relname = 'users' AND ch.relname <> 'users'"""
                )
            ).all()
            for t, col in refs:
                # rows of the demo businesses are gone already; what is left is account-level (sessions, sign-in audit)
                scope = " AND org_id IS NULL" if t in tables else ""
                c.execute(text(f'DELETE FROM "{t}" WHERE "{col}" = ANY(CAST(:u AS uuid[])){scope}'), {"u": users})  # noqa: S608
            c.execute(text("DELETE FROM users WHERE id = ANY(CAST(:u AS uuid[]))"), {"u": users})
    return len(orgs)


# ------------------------------------------------------------------------------------------------ entry points
def seed(
    client: Any,
    admin: Engine,
    *,
    days: int = 150,
    scale: float = 0.5,
    seed_value: int = 7,
    do_reset: bool = False,
    intelligence: bool = True,
    only: list[str] | None = None,
    log: Any = print,
) -> list[dict]:
    existing = demo_org_ids(admin)
    if existing and not do_reset:
        raise SystemExit(f"{len(existing)} demo business(es) already exist: run with --reset to replace them.")
    if do_reset:
        log(f"reset: removed {reset(admin)} demo business(es)")
    now = dt.datetime.now(IST)
    out = []
    for b in BUSINESSES:
        if only and b.key not in only:
            continue
        log(f"{DEMO_PREFIX}{b.name}: {days} days of synthetic history")
        out.append(build_business(client, b, days, scale, seed_value, now.date(), now, intelligence, log))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="delete existing demo businesses first")
    ap.add_argument("--days", type=int, default=150, help="days of history (150 = July to today)")
    ap.add_argument("--scale", type=float, default=0.5, help="multiply daily bill counts (1 = full volume, ~2x longer)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--only", nargs="*", choices=[b.key for b in BUSINESSES])
    ap.add_argument("--no-intelligence", action="store_true", help="skip data quality, forecasts and recommendations")
    a = ap.parse_args(argv)

    os.environ.setdefault("ACCESS_TOKEN_MINUTES", "720")  # the seed runs longer than a normal session
    os.environ.setdefault("JOBS_INLINE", "true")  # forecasts run inline instead of needing a worker
    os.environ.setdefault("CELERY_ALWAYS_EAGER", "true")
    os.environ.setdefault("LOG_LEVEL", "WARNING")  # thousands of in-process requests: keep the log readable
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    settings = get_settings()
    if settings.is_production:
        print("Refusing to seed demo data with ENVIRONMENT=production.", file=sys.stderr)
        return 2
    admin = create_engine(settings.database_admin_url)
    with TestClient(create_app(settings)) as client:
        results = seed(
            client,
            admin,
            days=a.days,
            scale=a.scale,
            seed_value=a.seed,
            do_reset=a.reset,
            intelligence=not a.no_intelligence,
            only=a.only,
        )
    print("\nDemo businesses (SYNTHETIC data). Password for every demo login:", DEMO_PASSWORD)
    for r in results:
        print(f"  {r['business']:<38} owner {r['owner']:<32} cashier {r['cashier']}")
        print(
            f"      {r['bills']} bills, {r['grns']} deliveries, {r['expenses']} expenses, {r['lost_sales']} lost sales "
            f"(out of stock), {r['api_calls']} API calls, {r['seconds']} s"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
