"""Promotion results observed in recorded sales (shared by the promotions API and the recommendation impact report)."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.promotions.models import Promotion
from app.sales.models import Sale, SaleItem

OBSERVED_NOTE = (
    "Observed results only. Incremental impact versus no promotion is not measured here; compare "
    "with the baseline in the promotion's recommendation."
)


def observed_performance(db: Session, p: Promotion) -> dict:
    """Bills, units, discount, net sales, cost and contribution on non-voided lines that carry this promotion."""
    bills, qty, disc, net, cost = db.execute(
        select(
            func.count(func.distinct(SaleItem.sale_id)),
            func.coalesce(func.sum(SaleItem.qty), 0),
            func.coalesce(func.sum(SaleItem.discount_amount), 0),
            func.coalesce(func.sum(SaleItem.taxable_value), 0),
            func.coalesce(func.sum(SaleItem.cost_total), 0),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(SaleItem.promotion_id == p.id, Sale.org_id == p.org_id, Sale.status != "voided")
    ).one()
    return {
        "promotion_id": str(p.id),
        "bills": bills,
        "units": str(qty),
        "discount_given": str(disc),
        "net_sales": str(net),
        "cost_of_goods": str(cost),
        "contribution": str(net - cost),
        "note": OBSERVED_NOTE,
    }
