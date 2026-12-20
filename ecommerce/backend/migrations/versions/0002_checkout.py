"""Persist checkout replay identity on commerce orders.

Revision ID: 0002_checkout
Revises: 0001_commerce
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_checkout"
down_revision: str | None = "0001_commerce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("checkout_key", sa.Uuid(), nullable=True), schema="commerce")
    op.add_column(
        "orders", sa.Column("checkout_fingerprint", sa.String(64), nullable=True), schema="commerce"
    )
    op.create_unique_constraint(
        op.f("uq_orders_customer_id"), "orders", ["customer_id", "checkout_key"], schema="commerce"
    )
    op.create_check_constraint(
        op.f("ck_orders_checkout_metadata"),
        "orders",
        "(checkout_key IS NULL AND checkout_fingerprint IS NULL) OR "
        "(checkout_key IS NOT NULL AND checkout_fingerprint IS NOT NULL)",
        schema="commerce",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_orders_checkout_metadata"), "orders", schema="commerce", type_="check"
    )
    op.drop_constraint(op.f("uq_orders_customer_id"), "orders", schema="commerce", type_="unique")
    op.drop_column("orders", "checkout_fingerprint", schema="commerce")
    op.drop_column("orders", "checkout_key", schema="commerce")
