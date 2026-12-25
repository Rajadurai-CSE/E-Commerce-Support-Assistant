"""Small explicit request contracts and shared response shapes."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from ecommerce_guardrails import redact_payment, sanitize_input
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

Content = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=8000),
    BeforeValidator(sanitize_input),
    AfterValidator(redact_payment),
]
Issue = Literal[
    "order_status",
    "policy_question",
    "delivery_delay",
    "refund_delay",
    "delivered_not_received",
    "missing_item",
    "payment_fraud",
    "unauthorized_order",
    "account_compromise",
    "suspected_fraud",
    "damaged_product",
    "wrong_product",
    "duplicate_payment",
    "customer_requested",
    "other",
]


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MessageView(Record):
    id: UUID
    sequence: int
    sender_type: str
    content: str
    citations: list[dict[str, Any]]
    selection: Literal["order", "item", "scope_changed"] | None = None
    created_at: datetime


class ConversationView(Record):
    id: UUID
    customer_id: UUID
    order_id: UUID | None
    selected_order_item_id: UUID | None = None
    general_chat_retention_hours: int | None = None
    issue_type: str | None
    ticket_id: UUID | None
    mode: str
    version: int
    escalation_choice: str
    escalation_eligible: bool
    escalation_reason: str | None
    request_state: str | None
    response_status: str | None
    response_due_at: datetime | None
    handoff_id: UUID | None = None
    confirmation_id: UUID | None = None
    confirmation_question: str | None = None
    confirmation_action: Literal["ticket", "handoff"] | None = None
    handoff_summary: str | None = None
    completed_checks: list[dict[str, Any]] = Field(default_factory=list)
    can_send_message: bool
    wait_expires_at: datetime | None
    messages: list[MessageView]


class EventView(Record):
    id: UUID
    event_type: str
    summary: str
    created_at: datetime


class TicketView(Record):
    id: UUID
    ticket_number: str
    customer_id: UUID
    order_id: UUID | None
    issue_type: str
    title: str
    description: str
    status: str
    response_due_at: datetime | None
    response_status: str
    remaining_minutes: int | None
    progress_at: datetime | None
    progress_summary: str | None
    claimed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    conversation_id: UUID | None
    events: list[EventView]
    conversation: ConversationView | None = None
    commerce_context: dict[str, Any] = Field(default_factory=dict)


class ConversationCreate(BaseModel):
    order_id: UUID | None = None
    issue_type: Issue | None = None
    resume: bool = False


class ClearChat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)


class ChatSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    item_id: UUID | None
    prompt_id: UUID | None = None


class CustomerMessage(BaseModel):
    content: Content
    client_message_id: UUID


class CustomerTurn(CustomerMessage):
    # Structured storefront operations require an unchanged AI-owned conversation.
    expected_version: int | None = Field(default=None, ge=1)


class InternalContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: UUID
    order_id: UUID | None = None
    issue_type: Issue
    expected_version: int = Field(ge=1)


class AssistantMessage(CustomerMessage):
    customer_id: UUID
    selection: Literal["order", "item"] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    expected_version: int = Field(ge=1)


class TicketCreate(BaseModel):
    customer_id: UUID
    conversation_id: UUID
    order_id: UUID | None = None
    issue_type: Issue
    subject_kind: Literal["order", "shipment", "order_item", "refund", "general"]
    shipment_id: UUID | None = None
    order_item_id: UUID | None = None
    refund_id: UUID | None = None
    title: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
        BeforeValidator(sanitize_input),
        AfterValidator(redact_payment),
    ]
    description: Content
    operation_key: UUID
    model_config = ConfigDict(extra="forbid")
    source_message_id: UUID | None = None
    response_due_at: datetime | None = None
    expected_version: int = Field(ge=1)


class HandoffCreate(BaseModel):
    customer_id: UUID
    conversation_id: UUID
    model_config = ConfigDict(extra="forbid")
    reason: Literal[
        "delivered_not_received",
        "payment_fraud",
        "unauthorized_order",
        "account_compromise",
        "suspected_fraud",
        "customer_requested",
        "overdue_ticket",
    ]
    source_message_id: UUID | None = None
    shipment_id: UUID | None = None
    summary: Content
    operation_key: UUID
    expected_version: int = Field(ge=1)


class Choice(BaseModel):
    choice: Literal["wait", "connect", "confirm", "decline", "keep_waiting", "ticket", "cancel"]
    confirmation_id: UUID | None = None
    handoff_id: UUID | None = None
    request_id: UUID


class HandoffView(Record):
    id: UUID
    conversation_id: UUID
    ticket_id: UUID | None
    status: str
    reason: str
    summary: str
    queued_at: datetime
    conversation: ConversationView | None = None


class Action(BaseModel):
    request_id: UUID


class Update(Action):
    content: Content
    meaningful: bool = False
    urgent: bool = False


class Resolution(Action):
    resolution: Content


class NotificationView(Record):
    id: UUID
    sequence: int
    type: str
    text: str
    ticket_id: UUID | None
    conversation_id: UUID | None
    read_at: datetime | None
    created_at: datetime
