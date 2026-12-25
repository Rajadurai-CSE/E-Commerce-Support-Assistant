"""Persist the selected order item and typed chat controls."""

import sqlalchemy as sa
from alembic import op

revision = "0004_chat_selection"
down_revision = "0003_direct_handoff"


def upgrade():
    op.add_column("conversations", sa.Column("selected_order_item_id", sa.Uuid()), schema="support")
    op.add_column("messages", sa.Column("selection", sa.String(20)), schema="support")


def downgrade():
    op.drop_column("messages", "selection", schema="support")
    op.drop_column("conversations", "selected_order_item_id", schema="support")
