"""Create the seven support-owned tables, independent of commerce migrations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_support"
down_revision = None
branch_labels = None
depends_on = None


def entity_columns():
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def foreign(table, column, target):
    return sa.ForeignKeyConstraint(
        [column], [f"support.{target}.id"], name=f"fk_{table}_{column}_{target}"
    )


def upgrade():
    op.create_table(
        "agents",
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("availability", sa.String(20), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_agents"),
        sa.CheckConstraint(
            "availability IN ('available','unavailable')", name="ck_agents_availability"
        ),
        schema="support",
    )
    op.create_table(
        "tickets",
        sa.Column("ticket_number", sa.String(30), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid()),
        sa.Column("issue_type", sa.String(40), nullable=False),
        sa.Column("subject_kind", sa.String(20), nullable=False),
        sa.Column("subject_key", sa.String(100), nullable=False),
        sa.Column("shipment_id", sa.Uuid()),
        sa.Column("order_item_id", sa.Uuid()),
        sa.Column("refund_id", sa.Uuid()),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("response_due_at", sa.DateTime(timezone=True)),
        sa.Column("claimed_by_agent_id", sa.Uuid()),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("commerce_context", JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_tickets"),
        sa.UniqueConstraint("ticket_number", name="uq_tickets_ticket_number"),
        foreign("tickets", "claimed_by_agent_id", "agents"),
        sa.CheckConstraint("status IN ('open','in_review','resolved')", name="ck_tickets_status"),
        sa.CheckConstraint(
            "subject_kind IN ('order','shipment','order_item','refund','general')",
            name="ck_tickets_subject_kind",
        ),
        schema="support",
    )
    for field in ("customer_id", "order_id", "status"):
        op.create_index(f"ix_tickets_{field}", "tickets", [field], schema="support")
    op.create_index(
        "uq_active_case_subject",
        "tickets",
        ["customer_id", "issue_type", "subject_key"],
        unique=True,
        schema="support",
        postgresql_where=sa.text("status IN ('open','in_review')"),
    )

    op.create_table(
        "conversations",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid()),
        sa.Column("issue_type", sa.String(40)),
        sa.Column("ticket_id", sa.Uuid()),
        sa.Column("mode", sa.String(30), nullable=False),
        sa.Column("escalation_choice", sa.String(20), nullable=False),
        sa.Column("choice_offered_at", sa.DateTime(timezone=True)),
        sa.Column("choice_selected_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("version", sa.Integer(), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        foreign("conversations", "ticket_id", "tickets"),
        sa.CheckConstraint(
            "mode IN ('ai','waiting_for_human','follow_up','human','closed')",
            name="ck_conversations_mode",
        ),
        sa.CheckConstraint(
            "escalation_choice IN ('not_offered','offered','wait','connect')",
            name="ck_conversations_escalation_choice",
        ),
        schema="support",
    )
    for field in ("customer_id", "order_id", "ticket_id"):
        op.create_index(f"ix_conversations_{field}", "conversations", [field], schema="support")
    op.create_table(
        "messages",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("sender_type", sa.String(20), nullable=False),
        sa.Column("agent_id", sa.Uuid()),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("client_message_id", sa.Uuid()),
        sa.Column("citations", JSONB(), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        foreign("messages", "conversation_id", "conversations"),
        foreign("messages", "agent_id", "agents"),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_message_sequence"),
        sa.UniqueConstraint("conversation_id", "client_message_id", name="uq_message_client_key"),
        sa.CheckConstraint(
            "sender_type IN ('customer','assistant','agent','system')",
            name="ck_messages_sender_type",
        ),
        sa.CheckConstraint("length(trim(content)) > 0", name="ck_messages_content"),
        schema="support",
    )
    op.create_index(
        "ix_messages_conversation_id", "messages", ["conversation_id"], schema="support"
    )
    op.create_table(
        "ticket_events",
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column("actor_agent_id", sa.Uuid()),
        sa.Column("visibility", sa.String(20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column("operation_key", sa.Uuid(), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_ticket_events"),
        foreign("ticket_events", "ticket_id", "tickets"),
        foreign("ticket_events", "actor_agent_id", "agents"),
        sa.UniqueConstraint("operation_key", name="uq_ticket_events_operation_key"),
        sa.CheckConstraint(
            "visibility IN ('customer','internal')", name="ck_ticket_events_visibility"
        ),
        schema="support",
    )
    op.create_index("ix_ticket_events_ticket_id", "ticket_events", ["ticket_id"], schema="support")
    op.create_table(
        "handoffs",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("assigned_agent_id", sa.Uuid()),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("completed_checks", JSONB(), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("wait_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timed_out_at", sa.DateTime(timezone=True)),
        sa.Column("assigned_at", sa.DateTime(timezone=True)),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("operation_key", sa.Uuid(), nullable=False),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_handoffs"),
        foreign("handoffs", "conversation_id", "conversations"),
        foreign("handoffs", "ticket_id", "tickets"),
        foreign("handoffs", "assigned_agent_id", "agents"),
        sa.UniqueConstraint("operation_key", name="uq_handoffs_operation_key"),
        sa.CheckConstraint(
            "status IN ('queued','assigned','completed','cancelled')", name="ck_handoffs_status"
        ),
        schema="support",
    )
    for field in ("conversation_id", "ticket_id"):
        op.create_index(f"ix_handoffs_{field}", "handoffs", [field], schema="support")
        op.create_index(
            f"uq_active_handoff_{'conversation' if field == 'conversation_id' else 'ticket'}",
            "handoffs",
            [field],
            unique=True,
            schema="support",
            postgresql_where=sa.text("status IN ('queued','assigned')"),
        )
    op.create_index(
        "uq_single_live_session",
        "handoffs",
        [sa.text("(1)")],
        unique=True,
        schema="support",
        postgresql_where=sa.text("status = 'assigned'"),
    )
    op.create_table(
        "notifications",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.Uuid()),
        sa.Column("conversation_id", sa.Uuid()),
        sa.Column("message_id", sa.Uuid()),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.String(160), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        *entity_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
        foreign("notifications", "ticket_id", "tickets"),
        foreign("notifications", "conversation_id", "conversations"),
        foreign("notifications", "message_id", "messages"),
        sa.UniqueConstraint("customer_id", "sequence", name="uq_notifications_customer_id"),
        sa.UniqueConstraint("dedupe_key", name="uq_notifications_dedupe_key"),
        schema="support",
    )
    op.create_index(
        "ix_notifications_customer_id", "notifications", ["customer_id"], schema="support"
    )


def downgrade():
    for table in (
        "notifications",
        "handoffs",
        "ticket_events",
        "messages",
        "conversations",
        "tickets",
        "agents",
    ):
        op.drop_table(table, schema="support")
