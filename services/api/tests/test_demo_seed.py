"""Demo environment (PROMPT §31): a tiny seed of the four demo businesses through the real API, then the reset.

The reset must remove only the demo businesses and demo accounts, and must not leave ledger protection switched off."""

from typing import Any

import pytest
from sqlalchemy import text

from app.scripts import seed_demo
from tests.conftest import make_business


def _scalar(admin_engine: Any, sql: str, **params: Any) -> Any:
    with admin_engine.connect() as c:
        return c.execute(text(sql), params).scalar()


def test_demo_seed_and_reset(client: Any, admin_engine: Any) -> None:
    # A real business whose name happens to look like a demo one: the reset must not touch it.
    lookalike = make_business(client, "kirana", name="[DEMO] Lookalike Real Shop")
    product = lookalike.post("/products", {"name": "Real product", "selling_price": "10"}, expected=201)
    lookalike.post(
        "/sales",
        {
            "client_txn_id": "lookalike-sale-1",
            "lines": [{"product_id": product["id"], "qty": "1"}],
            "payments": [{"method": "cash", "amount": "10"}],
        },
        expected=201,
    )

    results = seed_demo.seed(
        client, admin_engine, days=12, scale=0.08, do_reset=True, intelligence=False, log=lambda _: None
    )
    assert [r["business"] for r in results] == [seed_demo.DEMO_PREFIX + b.name for b in seed_demo.BUSINESSES]
    assert all(r["bills"] > 0 and r["grns"] > 0 for r in results), results
    orgs = seed_demo.demo_org_ids(admin_engine)
    assert len(orgs) == 4

    # every demo sale is flagged; recipes consumed ingredients; clothing sold as size variants; suppliers delivered
    assert (
        _scalar(admin_engine, "SELECT count(*) FROM sales WHERE org_id = ANY(CAST(:o AS uuid[])) AND NOT is_demo", o=orgs)
        == 0
    )
    qsr = next(r["org_id"] for r in results if r["business"].endswith("Momo & Burger Junction"))
    consumed = _scalar(
        admin_engine,
        "SELECT count(*) FROM stock_movements m JOIN products p ON p.id = m.product_id "
        "WHERE m.org_id = :o AND p.product_type = 'ingredient' AND m.qty < 0",
        o=qsr,
    )
    assert consumed > 0
    retail = next(r["org_id"] for r in results if r["business"].endswith("Trendz Fashion & General"))
    variants_sold = _scalar(
        admin_engine,
        "SELECT count(*) FROM sale_items i JOIN products p ON p.id = i.product_id "
        "WHERE i.org_id = :o AND p.parent_id IS NOT NULL",
        o=retail,
    )
    assert variants_sold > 0
    assert _scalar(admin_engine, "SELECT count(*) FROM goods_received_notes WHERE org_id = :o", o=retail) > 0

    # the demo owner can sign in with the published demo password
    r = client.post("/api/v1/auth/login", json={"email": "demo.kirana@example.com", "password": seed_demo.DEMO_PASSWORD})
    assert r.status_code == 200, r.text

    # seeding again without --reset refuses instead of duplicating
    with pytest.raises(SystemExit):
        seed_demo.seed(client, admin_engine, days=2, scale=0.05, intelligence=False, log=lambda _: None)

    assert seed_demo.reset(admin_engine) == 4
    assert seed_demo.demo_org_ids(admin_engine) == []
    assert _scalar(admin_engine, "SELECT count(*) FROM sales WHERE org_id = ANY(CAST(:o AS uuid[]))", o=orgs) == 0
    assert _scalar(admin_engine, "SELECT count(*) FROM stock_movements WHERE org_id = ANY(CAST(:o AS uuid[]))", o=orgs) == 0
    assert _scalar(admin_engine, "SELECT count(*) FROM users WHERE email LIKE 'demo.%@example.com'") == 0
    assert _scalar(admin_engine, "SELECT count(*) FROM sales WHERE org_id = :o", o=lookalike.org_id) == 1

    # ledger protection is back on after the reset transaction
    with pytest.raises(Exception, match="append-only"), admin_engine.begin() as c:
        c.execute(text("DELETE FROM stock_movements WHERE org_id = :o"), {"o": lookalike.org_id})
