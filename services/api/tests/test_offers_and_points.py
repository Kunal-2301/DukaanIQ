"""Spending loyalty points on a bill, and running offers applied at the counter. Figures are worked out by hand."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.promotions.engine import Item, Offer, apply, line_discounts
from tests.conftest import Api, add_member, make_business
from tests.helpers import product, sell

PHONE = "9811122233"


def _points(api: Api, phone: str = PHONE) -> int:
    return api.get("/pos/customer", params={"phone": phone})["loyalty_points"]


def test_customers_spend_points_on_a_bill(client):  # type: ignore[no-untyped-def]
    owner = make_business(client, "kirana", gst_status="unregistered")
    owner.put("/customers/loyalty-settings", {"enabled": True, "points_per_100": 10, "rupee_value_per_point": "0.50"})
    atta = product(owner, "Atta 5kg", "250", track_inventory=False)
    salt = product(owner, "Salt", "10", track_inventory=False)
    line = [{"product_id": atta["id"], "qty": "1"}]

    # 4 x 250 = 1000 -> 10 points per 100 = 100 points
    sell(owner, [{"product_id": atta["id"], "qty": "4"}], [{"method": "cash", "amount": "1000"}], customer_phone=PHONE)
    cashier = add_member(owner, "cashier")
    assert _points(cashier) == 100
    offers = cashier.get("/pos/offers")
    assert offers["loyalty"] == {"enabled": True, "points_per_100": 10, "rupee_value_per_point": "0.50"}
    cashier.get("/pos/customer", params={"phone": "9000000000"}, expected=404)

    # 60 points x 0.50 = 30 off a 250 bill: 12%, above the cashier's 10% limit, but points are not her discount
    sale = sell(cashier, line, [{"method": "cash", "amount": "220"}], customer_phone=PHONE, loyalty_points_redeem=60)
    assert (sale["grand_total"], sale["discount_total"], sale["loyalty_discount"]) == ("220.00", "30.00", "30.00")
    assert sale["loyalty_points_redeemed"] == 60 and sale["items"][0]["discount_amount"] == "30.00"
    assert _points(cashier) == 100 - 60 + 20  # earned on the 220 paid
    receipt = cashier.get(f"/sales/{sale['id']}/receipt", params={"format": "text"}).text
    assert "of which 60 points" in receipt and "-30.00" in receipt

    # refusals: more points than the customer has, more value than the bill, no customer
    r = sell(cashier, line, [{"method": "cash", "amount": "0.01"}], 422, customer_phone=PHONE, loyalty_points_redeem=61)
    assert r["error"]["code"] == "loyalty_insufficient_points" and r["error"]["details"]["balance"] == 60
    r = sell(
        cashier,
        [{"product_id": salt["id"], "qty": "1"}],
        [{"method": "cash", "amount": "1"}],
        422,
        customer_phone=PHONE,
        loyalty_points_redeem=60,
    )
    assert r["error"]["code"] == "loyalty_exceeds_bill"
    r = sell(cashier, line, [{"method": "cash", "amount": "245"}], 422, loyalty_points_redeem=10)
    assert r["error"]["code"] == "loyalty_customer_required"

    # voiding the bill gives the points back and takes back what it earned
    owner.post(f"/sales/{sale['id']}/void", {"reason": "Wrong customer"})
    assert _points(owner) == 100

    # a bill made offline keeps the points it was printed with, even past the balance (with a warning)
    off = sell(
        cashier,
        [{"product_id": atta["id"], "qty": "4", "unit_price": "250"}],
        [{"method": "cash", "amount": "750"}],
        customer_phone=PHONE,
        loyalty_points_redeem=500,
        origin="device_offline",
        provisional_bill_number="S1/OFF/ABCD1234/0001",
    )
    assert off["grand_total"] == "750.00" and any("below zero" in w for w in off["warnings"])
    assert _points(owner) == 100 - 500 + 70

    owner.put("/customers/loyalty-settings", {"enabled": False})
    r = sell(cashier, line, [{"method": "cash", "amount": "245"}], 422, customer_phone=PHONE, loyalty_points_redeem=10)
    assert r["error"]["code"] == "loyalty_disabled"


def test_running_offers_are_checked_against_their_rules(client):  # type: ignore[no-untyped-def]
    owner = make_business(client, "qsr", gst_status="unregistered")
    momos = product(owner, "Veg Momos", "100", track_inventory=False)
    coke = product(owner, "Cola", "50", track_inventory=False)
    cashier = add_member(owner, "cashier")

    def offer(name: str, kind: str, rules: dict, **kw: object) -> dict:
        p = owner.post("/promotions", {"name": name, "kind": kind, "rules": rules, **kw}, expected=201)
        owner.post(f"/promotions/{p['id']}/status", {"status": "active"})
        return p

    owner.post("/promotions", {"name": "Bad", "kind": "combo_price", "rules": {"product_ids": [momos["id"]]}}, expected=422)
    twenty = offer("Momos 20% off", "percent_off", {"percent": "20", "product_ids": [momos["id"]]})
    assert [o["id"] for o in cashier.get("/pos/offers")["offers"]] == [twenty["id"]]

    # 2 x 100 = 200, 20% = 40 off: above the cashier's 10% limit, but an offer the owner turned on
    line = {"product_id": momos["id"], "qty": "2", "promotion_id": twenty["id"]}
    sale = sell(cashier, [{**line, "promotion_discount": "40"}], [{"method": "upi", "amount": "160"}])
    item = sale["items"][0]
    assert (sale["grand_total"], item["discount_amount"], item["promotion_discount"]) == ("160.00", "40.00", "40.00")
    assert item["promotion_id"] == twenty["id"]
    r = sell(cashier, [{**line, "promotion_discount": "40.01"}], [{"method": "upi", "amount": "159.99"}], 422)
    assert r["error"]["code"] == "promotion_discount_too_large" and r["error"]["details"]["allowed"] == "40.00"
    # a manual discount on top still counts against her limit (25 of 200 > 10%)
    r = sell(
        cashier, [{**line, "promotion_discount": "40", "discount_amount": "25"}], [{"method": "upi", "amount": "135"}], 403
    )
    assert r["error"]["code"] == "discount_override_required"
    r = sell(
        cashier,
        [{"product_id": momos["id"], "qty": "1", "promotion_discount": "5"}],
        [{"method": "upi", "amount": "95"}],
        422,
    )
    assert "which offer" in r["error"]["message"]

    # paused: refused online, kept on a bill printed offline
    owner.post(f"/promotions/{twenty['id']}/status", {"status": "paused"})
    r = sell(cashier, [{**line, "promotion_discount": "40"}], [{"method": "upi", "amount": "160"}], 422)
    assert r["error"]["code"] == "promotion_not_running"
    sell(
        cashier,
        [{**line, "promotion_discount": "40", "unit_price": "100"}],
        [{"method": "upi", "amount": "160"}],
        origin="device_offline",
        provisional_bill_number="Q1/OFF/ABCD1234/0001",
    )

    # a happy hour outside the current hour is not running
    h = dt.datetime.now(ZoneInfo("Asia/Kolkata")).hour
    later = offer("Later", "percent_off", {"percent": "10"}, start_hour=(h + 2) % 24, end_hour=(h + 3) % 24 or 24)
    r = sell(
        cashier,
        [{"product_id": coke["id"], "qty": "1", "promotion_id": later["id"], "promotion_discount": "5"}],
        [{"method": "cash", "amount": "45"}],
        422,
    )
    assert r["error"]["code"] == "promotion_not_running"

    # combo: momos + cola for 130, so 20 off one set, shared by price: 13.33 and 6.67
    combo = offer("Momo meal", "combo_price", {"product_ids": [momos["id"], coke["id"]], "combo_price": "130"})
    sale = sell(
        cashier,
        [
            {"product_id": momos["id"], "qty": "1", "promotion_id": combo["id"], "promotion_discount": "13.33"},
            {"product_id": coke["id"], "qty": "1", "promotion_id": combo["id"], "promotion_discount": "6.67"},
        ],
        [{"method": "cash", "amount": "130"}],
    )
    assert sale["grand_total"] == "130.00"
    perf = owner.get(f"/promotions/{combo['id']}/performance")
    assert (perf["bills"], perf["discount_given"]) == (1, "20.00")


def _items(*rows: tuple[str, str | None, str, str]) -> list[Item]:
    return [Item(p, c, Decimal(price), Decimal(qty)) for p, c, price, qty in rows]


def test_offer_engine_by_hand():
    cart = _items(("momo", "food", "100", "3"), ("cola", "drink", "50", "2"), ("rice", "food", "80", "1.5"))
    # buy one get one on momos: 3 bought -> 1 free (whole units)
    assert line_discounts(Offer("a", "bogo", {"product_id": "momo"}), cart) == {0: Decimal("100.00")}
    # buy momo get cola: min(3, 2) = 2 colas free, the momo line is claimed with nothing off
    assert line_discounts(Offer("b", "bogo", {"product_id": "momo", "free_product_id": "cola"}), cart) == {
        0: Decimal("0"),
        1: Decimal("100.00"),
    }
    # 10% off food: 300 -> 30, 1.5 x 80 = 120 -> 12
    food = Offer("c", "percent_off", {"percent": "10", "category_ids": ["food"]})
    assert line_discounts(food, cart) == {0: Decimal("30.00"), 2: Decimal("12.00")}
    # Rs 20 off each unit, never more than the line: rice 1.5 x 20 = 30
    assert line_discounts(Offer("d", "flat_off", {"amount": "20", "product_ids": ["rice"]}), cart) == {2: Decimal("30.00")}
    # nonsense rules apply nothing
    assert line_discounts(Offer("e", "percent_off", {"percent": "95"}), cart) == {}
    assert line_discounts(Offer("f", "combo_price", {"product_ids": ["momo", "cola"], "combo_price": "200"}), cart) == {}
    # together: bogo momos (100) beats 10% food on momos (30); rice still gets the food offer; one offer per line
    got = apply([food, Offer("a", "bogo", {"product_id": "momo"})], cart)
    assert got == [("a", Decimal("100.00")), None, ("c", Decimal("12.00"))]
