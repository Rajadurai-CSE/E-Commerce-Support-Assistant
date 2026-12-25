"""Support-owned cases, conversations and one manual human support queue."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        schema="support",
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        },
    )


class Entity:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Agent(Entity, Base):
    __tablename__ = "agents"
    display_name: Mapped[str] = mapped_column(String(120))
    availability: Mapped[str] = mapped_column(String(20), default="available")
    __table_args__ = (
        CheckConstraint("availability IN ('available','unavailable')", name="availability"),
    )


class Ticket(Entity, Base):
    __tablename__ = "tickets"
    ticket_number: Mapped[str] = mapped_column(String(30), unique=True)
    customer_id: Mapped[UUID] = mapped_column(index=True)
    order_id: Mapped[UUID | None] = mapped_column(index=True)
    issue_type: Mapped[str] = mapped_column(String(40))
    subject_kind: Mapped[str] = mapped_column(String(20))
    subject_key: Mapped[str] = mapped_column(String(100))
    shipment_id: Mapped[UUID | None]
    order_item_id: Mapped[UUID | None]
    refund_id: Mapped[UUID | None]
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    response_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    progress_summary: Mapped[str | None] = mapped_column(Text)
    priority_reason: Mapped[str | None] = mapped_column(String(40))
    claimed_by_agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.agents.id"))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    commerce_context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        CheckConstraint("status IN ('open','in_review','resolved')", name="status"),
        CheckConstraint(
            "subject_kind IN ('order','shipment','order_item','refund','general')",
            name="subject_kind",
        ),
        Index(
            "uq_active_case_subject",
            "customer_id",
            "issue_type",
            "subject_key",
            unique=True,
            postgresql_where=text("status IN ('open','in_review')"),
        ),
    )


class Conversation(Entity, Base):
    __tablename__ = "conversations"
    customer_id: Mapped[UUID] = mapped_column(index=True)
    order_id: Mapped[UUID | None] = mapped_column(index=True)
    selected_order_item_id: Mapped[UUID | None]
    last_customer_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issue_type: Mapped[str | None] = mapped_column(String(40))
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.tickets.id"), index=True)
    mode: Mapped[str] = mapped_column(String(30), default="ai")
    escalation_choice: Mapped[str] = mapped_column(String(20), default="not_offered")
    choice_offered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    choice_selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_action: Mapped[dict | None] = mapped_column(JSONB)
    human_request_id: Mapped[UUID | None]
    request_state: Mapped[str | None] = mapped_column(String(20))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        CheckConstraint(
            "mode IN ('ai','waiting_for_human','follow_up','human','closed')", name="mode"
        ),
        CheckConstraint(
            "escalation_choice IN ('not_offered','offered','wait','connect')",
            name="escalation_choice",
        ),
    )


class ChatCleanup(Base):
    """Durable deletion requests contain no transcript or customer details."""

    __tablename__ = "chat_cleanup"
    conversation_id: Mapped[UUID] = mapped_column(primary_key=True)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Entity, Base):
    __tablename__ = "messages"
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("support.conversations.id"), index=True
    )
    sequence: Mapped[int] = mapped_column(BigInteger)
    sender_type: Mapped[str] = mapped_column(String(20))
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.agents.id"))
    content: Mapped[str] = mapped_column(Text)
    client_message_id: Mapped[UUID | None]
    selection: Mapped[str | None] = mapped_column(String(20))
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_message_sequence"),
        UniqueConstraint("conversation_id", "client_message_id", name="uq_message_client_key"),
        CheckConstraint(
            "sender_type IN ('customer','assistant','agent','system')", name="sender_type"
        ),
        CheckConstraint("length(trim(content)) > 0", name="content"),
    )


class TicketEvent(Entity, Base):
    __tablename__ = "ticket_events"
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("support.tickets.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.agents.id"))
    visibility: Mapped[str] = mapped_column(String(20), default="customer")
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    operation_key: Mapped[UUID] = mapped_column(unique=True)
    __table_args__ = (CheckConstraint("visibility IN ('customer','internal')", name="visibility"),)


class Handoff(Entity, Base):
    __tablename__ = "handoffs"
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("support.conversations.id"), index=True
    )
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.tickets.id"), index=True)
    reason: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    assigned_agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.agents.id"))
    summary: Mapped[str] = mapped_column(Text)
    completed_checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    wait_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timed_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    operation_key: Mapped[UUID] = mapped_column(unique=True)
    __table_args__ = (
        CheckConstraint("status IN ('queued','assigned','completed','cancelled')", name="status"),
        Index(
            "uq_active_handoff_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status IN ('queued','assigned')"),
        ),
        Index(
            "uq_active_handoff_ticket",
            "ticket_id",
            unique=True,
            postgresql_where=text("status IN ('queued','assigned')"),
        ),
        Index(
            "uq_single_live_session",
            text("(1)"),
            unique=True,
            postgresql_where=text("status = 'assigned'"),
        ),
    )


class Notification(Entity, Base):
    __tablename__ = "notifications"
    customer_id: Mapped[UUID] = mapped_column(index=True)
    sequence: Mapped[int] = mapped_column(BigInteger)
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.tickets.id"))
    conversation_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.conversations.id"))
    message_id: Mapped[UUID | None] = mapped_column(ForeignKey("support.messages.id"))
    type: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("customer_id", "sequence"),)
