"""loyalty redemption and offers at the counter

Bills record the points a customer spent and what they took off, and each line records how much of its discount came
from an offer (the rest is a manual discount, which counts against the cashier's limit).

Revision ID: 7c3d9e1f2a4b
Revises: 5a1e0c7b9d2f
Create Date: 2026-12-05 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c3d9e1f2a4b"
down_revision: str | None = "5a1e0c7b9d2f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sales", sa.Column("loyalty_points_redeemed", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("sales", sa.Column("loyalty_discount", sa.Numeric(14, 2), nullable=False, server_default="0"))
    op.add_column("sale_items", sa.Column("promotion_discount", sa.Numeric(14, 2), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("sale_items", "promotion_discount")
    op.drop_column("sales", "loyalty_discount")
    op.drop_column("sales", "loyalty_points_redeemed")
