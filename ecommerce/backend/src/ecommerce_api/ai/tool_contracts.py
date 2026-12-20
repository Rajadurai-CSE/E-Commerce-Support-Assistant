"""Strict public inputs and the shared, JSON-serializable tool result."""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ToolName = Literal[
    "list_customer_orders",
    "view_order_details",
    "search_policies",
    "get_ticket_details",
    "create_support_ticket",
    "escalate_to_human",
]
Topic = Literal["shipping", "refunds", "returns", "seller", "general"]


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class ListOrders(NoArguments):
    limit: int = Field(default=6, ge=1, le=10)
    offset: int = Field(default=0, ge=0, le=10000)


class ViewOrder(NoArguments):
    focus: Literal["details", "tracking", "refund", "delivery_dispute", "missing_item"] = Field(
        default="details",
        description="Use details for general questions or return eligibility, "
        "tracking for shipment status, refund for refund status, delivery_dispute for "
        "a delivered parcel not received.",
    )
    item_name: str | None = Field(
        default=None, min_length=1, max_length=160, description="Item as named by the customer."
    )
    order_number: str | None = Field(default=None, min_length=1, max_length=80)


class SearchPolicies(NoArguments):
    query: str = Field(min_length=1, max_length=2000)
    topic: Topic | None = None


class CreateTicket(NoArguments):
    issue_type: Literal[
        "delivery_delay",
        "refund_delay",
        "missing_item",
        "damaged_product",
        "wrong_product",
        "duplicate_payment",
    ]
    description: str = Field(min_length=1, max_length=1000)
    item_name: str | None = Field(default=None, min_length=1, max_length=160)
    reference: str | None = Field(default=None, min_length=1, max_length=100)


class RequestHandoff(NoArguments):
    reason: Literal[
        "delivered_not_received",
        "unauthorized_order",
        "payment_fraud",
        "account_compromise",
        "suspected_fraud",
        "customer_requested",
        "overdue_ticket",
    ]
    summary: str = Field(min_length=1, max_length=1000)
    tracking_number: str | None = Field(
        default=None, min_length=1, max_length=100,
        description="For a delivery dispute, select the affected parcel from this order.",
    )


@dataclass(frozen=True)
class ToolSpec:
    description: str
    arguments: type[BaseModel]


TOOLS: dict[ToolName, ToolSpec] = {
    "list_customer_orders": ToolSpec(
        "List recent orders for the current customer, newest first.", ListOrders
    ),
    "view_order_details": ToolSpec(
        "Read a selected or customer-supplied order, its items, shipments and refunds.", ViewOrder
    ),
    "search_policies": ToolSpec(
        "Find current store policy passages and citation references.", SearchPolicies
    ),
    "get_ticket_details": ToolSpec(
        "Read the linked ticket's status, progress and response commitment.", NoArguments
    ),
    "create_support_ticket": ToolSpec(
        "After an order lookup, request asynchronous investigation. Supply the customer's "
        "item name for missing, damaged or incorrect goods.",
        CreateTicket,
    ),
    "escalate_to_human": ToolSpec(
        "Offer live help for urgent reports or an explicit request. The customer confirms "
        "before queueing. No ticket is created.",
        RequestHandoff,
    ),
}


class Evidence(BaseModel):
    kind: Literal["order", "shipment", "refund", "order_item", "policy_chunk", "ticket"]
    id: str
    document_id: str | None = None


class ToolError(BaseModel):
    code: str
    message: str


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["success", "clarification_required", "not_found", "denied", "error"]
    data: dict[str, Any] = Field(default_factory=dict)
    evidence: list[Evidence] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    allowed_actions: list[ToolName] = Field(default_factory=list)
    completed_actions: list[
        Literal["ticket_created", "ticket_reused", "ticket_reopened", "handoff_queued"]
    ] = Field(default_factory=list)
    error: ToolError | None = None
