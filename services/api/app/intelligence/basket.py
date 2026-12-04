"""Market basket analysis: Apriori-style frequent itemsets (size 2 and 3) and association rules with support,
confidence, lift, frequency, basket value, and the combined contribution margin of the items at current cost."""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter
from decimal import Decimal
from itertools import combinations
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.ids import new_id
from app.intelligence.models import BasketAssociation
from app.products.models import Product
from app.sales.models import Sale, SaleItem


def mine(baskets: list[frozenset[str]], min_support: float = 0.01, min_count: int = 5, max_len: int = 3) -> list[dict]:
    """Pure function. Returns rules A -> B (A of size 1-2, B single item) meeting support thresholds.
    Apriori pruning: only itemsets whose subsets are frequent are counted."""
    n = len(baskets)
    if n == 0:
        return []
    threshold = max(min_count, int(min_support * n + 0.999))
    c1 = Counter(i for b in baskets for i in b)
    freq: dict[frozenset[str], int] = {frozenset([i]): c for i, c in c1.items() if c >= threshold}
    level = [k for k in freq]
    for size in range(2, max_len + 1):
        items = sorted({i for s in level for i in s})
        counts: Counter[frozenset[str]] = Counter()
        for b in baskets:
            cand = [i for i in b if i in items]
            for combo in combinations(sorted(cand), size):
                fs = frozenset(combo)
                if all(frozenset(sub) in freq for sub in combinations(combo, size - 1)):
                    counts[fs] += 1
        level = [k for k, c in counts.items() if c >= threshold]
        for k in level:
            freq[k] = counts[k]
        if not level:
            break
    rules: list[dict[str, Any]] = []
    for itemset, cnt in freq.items():
        if len(itemset) < 2:
            continue
        for cons in itemset:
            ante = itemset - {cons}
            conf = cnt / freq[ante]
            lift = conf / (freq[frozenset([cons])] / n)
            rules.append(
                {
                    "antecedent": sorted(ante),
                    "consequent": [cons],
                    "count": cnt,
                    "support": cnt / n,
                    "confidence": conf,
                    "lift": lift,
                }
            )
    rules.sort(key=lambda r: (-r["lift"], -r["count"]))
    return rules


def analyse(
    db: Session,
    org_id: uuid.UUID,
    store_id: uuid.UUID | None,
    tz: str,
    days: int = 90,
    min_support: float = 0.01,
    min_count: int = 5,
    persist: bool = True,
) -> dict:
    end = dt.datetime.now(ZoneInfo(tz))
    start = end - dt.timedelta(days=days)
    q = (
        select(SaleItem.sale_id, SaleItem.product_id, Sale.grand_total)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(Sale.org_id == org_id, Sale.status != "voided", Sale.sold_at >= start)
    )
    if store_id:
        q = q.where(Sale.store_id == store_id)
    by_sale: dict[uuid.UUID, set[str]] = {}
    totals: dict[uuid.UUID, Decimal] = {}
    for sid, pid, total in db.execute(q):
        by_sale.setdefault(sid, set()).add(str(pid))
        totals[sid] = Decimal(total)
    sale_ids = list(by_sale)
    baskets = [frozenset(by_sale[s]) for s in sale_ids]
    multi = sum(1 for b in baskets if len(b) > 1)
    rules = mine(baskets, min_support, min_count)[:200]
    # unit margins at current price/cost (net of GST if price includes tax is handled approximately by rate)
    ids = {i for r in rules for i in r["antecedent"] + r["consequent"]}
    prods = {str(p.id): p for p in db.scalars(select(Product).where(Product.id.in_([uuid.UUID(i) for i in ids] or [None])))}
    margins = _unit_margins(db, org_id, store_id, list(prods), start)
    run_id = new_id()
    out = []
    for r in rules:
        items = r["antecedent"] + r["consequent"]
        both = [totals[s] for s, b in zip(sale_ids, baskets, strict=True) if set(items) <= b]
        avg_value = sum(both, Decimal(0)) / len(both) if both else None
        cm = [margins.get(i) for i in items]
        known = [m for m in cm if m is not None]
        combined = sum(known, Decimal(0)) if len(known) == len(cm) else None
        row = {
            **r,
            "antecedent_names": [prods[i].name for i in r["antecedent"] if i in prods],
            "consequent_names": [prods[i].name for i in r["consequent"] if i in prods],
            "avg_basket_value": str(round(avg_value, 2)) if avg_value is not None else None,
            "combined_unit_margin": str(round(combined, 2)) if combined is not None else None,
            "support": round(r["support"], 4),
            "confidence": round(r["confidence"], 4),
            "lift": round(r["lift"], 3),
        }
        out.append(row)
    if persist and out:
        db.execute(
            delete(BasketAssociation).where(
                BasketAssociation.org_id == org_id,
                BasketAssociation.store_id == store_id if store_id else BasketAssociation.store_id.is_(None),
            )
        )
        for r in out:
            db.add(
                BasketAssociation(
                    org_id=org_id,
                    store_id=store_id,
                    run_id=run_id,
                    antecedent=r["antecedent"],
                    consequent=r["consequent"],
                    support=Decimal(str(r["support"])),
                    confidence=Decimal(str(r["confidence"])),
                    lift=Decimal(str(r["lift"])),
                    frequency=r["count"],
                    avg_basket_value=Decimal(r["avg_basket_value"]) if r["avg_basket_value"] else None,
                    combined_margin=Decimal(r["combined_unit_margin"]) if r["combined_unit_margin"] else None,
                    window_start=start.date(),
                    window_end=end.date(),
                )
            )
        db.flush()
    return {
        "bills": len(baskets),
        "multi_item_bills": multi,
        "window_days": days,
        "min_support": min_support,
        "min_count": min_count,
        "rules": out,
        "method": "Apriori (itemsets up to 3 items). Lift > 1 means the items are bought together more often than "
        "chance; it does not prove one causes the other.",
        "note": None if multi >= 50 else "Fewer than 50 multi-item bills: associations are not reliable yet.",
    }


def _unit_margins(
    db: Session, org_id: uuid.UUID, store_id: uuid.UUID | None, product_ids: list[str], since: dt.datetime
) -> dict[str, Decimal]:
    """Average realised contribution per unit (net sales - cost) per product over the window."""
    if not product_ids:
        return {}
    q = (
        select(
            SaleItem.product_id,
            func.sum(SaleItem.taxable_value - SaleItem.cost_total),
            func.sum(SaleItem.qty),
            func.sum(SaleItem.cost_total),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(
            Sale.org_id == org_id,
            Sale.status != "voided",
            Sale.sold_at >= since,
            SaleItem.product_id.in_([uuid.UUID(p) for p in product_ids]),
        )
        .group_by(SaleItem.product_id)
    )
    if store_id:
        q = q.where(Sale.store_id == store_id)
    out = {}
    for pid, margin, qty, cost in db.execute(q):
        if qty and cost and Decimal(cost) > 0:  # no margin claim without a recorded cost
            out[str(pid)] = Decimal(margin) / Decimal(qty)
    return out
