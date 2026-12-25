"""Track customer activity and keep retryable requests for AI memory deletion."""

import sqlalchemy as sa
from alembic import op

revision = "0005_general_chat_retention"
down_revision = "0004_chat_selection"


def upgrade():
    op.add_column(
        "conversations",
        sa.Column("last_customer_message_at", sa.DateTime(timezone=True)),
        schema="support",
    )
    op.execute("""
        UPDATE support.conversations AS c SET last_customer_message_at = m.last_sent
        FROM (
            SELECT conversation_id, max(created_at) AS last_sent FROM support.messages
            WHERE sender_type = 'customer' GROUP BY conversation_id
        ) AS m WHERE c.id = m.conversation_id AND c.order_id IS NULL AND c.ticket_id IS NULL
    """)
    op.create_table(
        "chat_cleanup",
        sa.Column("conversation_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        schema="support",
    )


def downgrade():
    op.drop_table("chat_cleanup", schema="support")
    op.drop_column("conversations", "last_customer_message_at", schema="support")
