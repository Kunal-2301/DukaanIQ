"""Offer cases computed by the server's offer engine, for the web POS to check its own copy against.

The POS applies running offers on the device (offline too) and the server refuses an offer discount larger than the
offer gives, so both must agree to the paisa. This script runs `promotions.engine.apply` and `is_running` on seeded
random carts, offers and times and writes `apps/web/src/lib/pos/promotions.fixture.json`;
`src/lib/pos/promotions.test.ts` replays them. `tests/test_pos_fixture.py` fails when the engine changes and the file
was not regenerated.

    uv run python -m app.scripts.pos_promotions_fixture
"""

from __future__ import annotations

import datetime as dt
import json
import random
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.money import q2
from app.promotions.engine import Item, Offer, apply, is_running

FIXTURE = Path(__file__).resolve().parents[4] / "apps" / "web" / "src" / "lib" / "pos" / "promotions.fixture.json"

PRODUCTS = [f"0193a000-0000-7000-8000-{n:012d}" for n in range(1, 6)]
CATEGORIES = ["0193b000-0000-7000-8000-000000000001", "0193b000-0000-7000-8000-000000000002"]
STORES = ["0193c000-0000-7000-8000-000000000001", "0193c000-0000-7000-8000-000000000002"]


def _offer(rng: random.Random, n: int) -> dict[str, Any]:
    oid = f"0193d000-0000-7000-8000-{rng.randint(1, 999999):012d}{n}"[:36]
    kind = rng.choice(["percent_off", "percent_off", "flat_off", "combo_price", "bogo", "clearance", "happy_hour", "combo"])
    some = rng.sample(PRODUCTS, rng.randint(1, 3))
    rules: dict[str, Any]
    if kind in ("percent_off", "clearance", "happy_hour"):
        key = "percent" if kind == "percent_off" else "discount_pct"
        target = rng.choice(["all", "products", "categories"])
        rules = {key: rng.choice(["5", "10", "12.5", "15", "20", "33.33", "0", "95"])}
        if target == "products":
            rules["product_ids"] = some
        elif target == "categories":
            rules["category_ids"] = rng.sample(CATEGORIES, 1)
    elif kind == "flat_off":
        rules = {"amount": rng.choice(["5", "10", "20", "49.50", "0"]), "product_ids": some}
    elif kind in ("combo_price", "combo"):
        pick = rng.sample(PRODUCTS, rng.randint(2, 3))
        rules = {"product_ids": pick, "combo_price": rng.choice(["99", "149", "199.50", "250", "1"])}
    else:
        buy = rng.choice(PRODUCTS)
        rules = {"product_id": buy}
        if rng.random() < 0.5:
            rules["free_product_id"] = rng.choice(PRODUCTS)
    return {"id": oid, "kind": kind, "rules": rules}


def apply_cases(n: int = 300, seed: int = 20261205) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        items: list[dict[str, Any]] = []
        for _ in range(rng.randint(1, 6)):
            weighed = rng.random() < 0.2
            items.append(
                {
                    "product_id": rng.choice(PRODUCTS),
                    "category_id": rng.choice([*CATEGORIES, None]),
                    "unit_price": str(q2(Decimal(rng.choice([rng.randint(5, 400), rng.randint(100, 49999) / 100])))),
                    "qty": str(
                        (Decimal(rng.randint(50, 5000)) / 1000 if weighed else Decimal(rng.randint(1, 7))).quantize(
                            Decimal("0.0001")
                        )
                    ),
                }
            )
        offers = [_offer(rng, i) for i in range(rng.randint(0, 4))]
        res = apply(
            [Offer(o["id"], o["kind"], o["rules"]) for o in offers],
            [Item(i["product_id"], i["category_id"], Decimal(i["unit_price"]), Decimal(i["qty"])) for i in items],
        )
        out.append({"items": items, "offers": offers, "expected": [[r[0], str(r[1])] if r else None for r in res]})
    return out


def running_cases(n: int = 120, seed: int = 5) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        start = rng.choice([None, 0, 9, 15, 17, 22])
        end = rng.choice([None, 1, 11, 18, 24]) if rng.random() < 0.8 else None
        sched: dict[str, Any] = {
            "status": rng.choice(["active"] * 6 + ["paused", "draft"]),
            "store_id": rng.choice([None, None, *STORES]),
            "starts_on": rng.choice([None, None, "2026-12-01", "2026-12-06"]),
            "ends_on": rng.choice([None, None, "2026-12-04", "2026-12-31"]),
            "days_of_week": rng.choice([None, None, [], [0, 1, 2, 3, 4], [5, 6], [3]]),
            "start_hour": start,
            "end_hour": end,
        }
        local = dt.datetime(2026, 12, rng.randint(1, 10), rng.randint(0, 23), rng.randint(0, 59))
        at = rng.choice(STORES)
        ok = is_running(
            **{**sched, **{k: dt.date.fromisoformat(v) if v else None for k, v in sched.items() if k.endswith("_on")}},
            at_store=at,
            local=local,
        )
        out.append({**sched, "at_store": at, "local": local.strftime("%Y-%m-%dT%H:%M"), "expected": ok})
    return out


def render() -> str:
    """One compact case per line (diff-friendly)."""
    a = ",\n".join(json.dumps(c, separators=(",", ":")) for c in apply_cases())
    r = ",\n".join(json.dumps(c, separators=(",", ":")) for c in running_cases())
    return (
        '{"generated_by":"services/api/app/scripts/pos_promotions_fixture.py","apply":[\n'
        + a
        + '\n],"running":[\n'
        + r
        + "\n]}\n"
    )


def main() -> None:
    FIXTURE.write_text(render())
    print(f"wrote {FIXTURE}")


if __name__ == "__main__":
    main()
