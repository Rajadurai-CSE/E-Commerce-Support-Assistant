"""Separate live handoffs from tickets and persist scoped customer choices."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_direct_handoff"
down_revision = "0002_response_window"


def upgrade():
    op.alter_column("handoffs", "ticket_id", nullable=True, schema="support")
    op.add_column("conversations", sa.Column("pending_action", JSONB()), schema="support")


def downgrade():
    # Refuse a lossy downgrade if any independent handoffs exist.
    op.alter_column("handoffs", "ticket_id", nullable=False, schema="support")
    op.drop_column("conversations", "pending_action", schema="support")
