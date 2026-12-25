"""Request-scoped commerce and support operations behind the public tool registry."""

import logging
from functools import wraps
from time import perf_counter
from uuid import NAMESPACE_URL, UUID, uuid5

from ecommerce_guardrails import redact_payment, sanitize_value
from sqlalchemy.orm import Session

from ecommerce_api.ai.tool_contracts import ToolResult
from ecommerce_api.ai.tool_results import ticket_result
from ecommerce_api.commerce import order_support
from ecommerce_api.commerce.service import get_order_detail, list_customer_orders
from ecommerce_api.config import Settings
from ecommerce_api.knowledge.service import search_documents
from ecommerce_api.support_client import SupportClient, SupportError

logger = logging.getLogger(__name__)


def trace_tool(method):
    """Log tool execution metadata without raw queries, descriptions or results."""

    @wraps(method)
    def invoke(self, *args, **kwargs):
        started = perf_counter()
        fields = {
            "conversation_id": self.conversation.get("id"),
            "message_id": self.message_id,
            "tool": method.__name__,
        }
        logger.info("ai.tool_started", extra={"fields": fields})
        before = len(self.steps)
        try:
            result = method(self, *args, **kwargs)
        except Exception as exc:
            logger.warning(
                "ai.tool_failed",
                extra={
                    "fields": {
                        **fields,
                        "error_type": type(exc).__name__,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                    }
                },
            )
            raise
        logger.info(
            "ai.tool_completed",
            extra={
                "fields": {
                    **fields,
                    "status": "completed",
                    "duration_ms": round((perf_counter() - started) * 1000, 2),
                    **{
                        k: v
                        for step in self.steps[before:]
                        for k, v in step.items()
                        if k in ("ticket_id", "outcome")
                    },
                }
            },
        )
        return result

    return invoke


class AssistantTools:
    def __init__(
        self,
        session: Session,
        support: SupportClient,
        conversation: dict,
        message_id: str,
        *,
        settings: Settings | None = None,
    ):
        self.session = session
        self.support = support
        self.conversation = conversation
        self.message_id = message_id
        self.steps: list[dict] = []
        self.settings = settings or Settings()

    @property
    def customer_id(self) -> str:
        return str(self.conversation["customer_id"])

    def operation_key(self, action: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"support-ai:{self.message_id}:{action}"))

    def resolve_order(self, number: str | None) -> order_support.OrderResolution:
        return order_support.resolve_order(
            self.session,
            UUID(self.customer_id),
            linked_id=self.conversation.get("order_id"),
            number=number,
        )

    @trace_tool
    def context(self, order_id: str | None, issue_type: str) -> dict:
        payload = {
            "customer_id": self.customer_id,
            "order_id": order_id,
            "issue_type": issue_type,
            "expected_version": self.conversation["version"],
        }
        self.conversation = self.support.context(str(self.conversation["id"]), payload)
        return self.conversation

    def refresh(self) -> None:
        """Never adopt a newer turn's version to authorize this turn's operations."""
        current = self.conversation
        fresh = self.support.conversation(self.customer_id, str(current["id"]))
        if any(
            fresh.get(k) != current.get(k)
            for k in (
                "id",
                "customer_id",
                "version",
                "ticket_id",
                "order_id",
                "selected_order_item_id",
            )
        ):
            raise SupportError(409, "conversation_changed", "The conversation changed.")
        self.conversation = fresh

    def list_customer_orders(self, *, limit: int, offset: int) -> dict:
        page = list_customer_orders(
            self.session, UUID(self.customer_id), limit=limit, offset=offset
        )
        return page.model_dump(
            mode="json", exclude={"items": {"__all__": {"payment_status", "item_titles"}}}
        )

    def view_order_details(self, order_id: str) -> dict:
        detail = get_order_detail(self.session, UUID(self.customer_id), UUID(order_id))
        # Addresses/payment profiles are unnecessary model context for order support.
        facts = detail.model_dump(
            mode="json", exclude={"shipping_address_snapshot", "payment_snapshot"}
        )
        return sanitize_value(facts)

    def search_policies(self, query: str, topic: str | None, diagnostics: dict) -> list[dict]:
        return search_documents(
            self.session,
            redact_payment(query),
            topic=topic if self.settings.retrieval_filter_topic else None,
            limit=3,
            settings=self.settings,
            diagnostics=diagnostics,
        )

    def get_ticket_details(self) -> dict | None:
        ticket_id = self.conversation.get("ticket_id")
        if ticket_id is None:
            return None
        return self.support.request(
            "GET", f"/api/v1/customers/{self.customer_id}/tickets/{ticket_id}"
        )

    @trace_tool
    def create_support_ticket(
        self,
        order: dict,
        issue_type: str,
        *,
        subject_kind: str,
        subject_id: str | None,
        description: str,
    ) -> ToolResult:
        """Caller supplies only a subject selected from verified order records."""
        permitted = {
            "order": {str(order["id"])},
            "shipment": {str(row["id"]) for row in order["shipments"]},
            "order_item": {str(row["id"]) for row in order["items"]},
            "refund": {str(row["id"]) for row in order["refunds"]},
        }
        if subject_kind not in permitted or subject_id not in permitted[subject_kind]:
            raise ValueError("Ticket subject was not verified against this customer's order")
        if issue_type == "delivery_delay":
            if subject_kind not in {"order", "shipment"}:
                raise ValueError("A delivery delay needs a verified order or parcel subject")
            source = (
                order
                if subject_kind == "order"
                else next(row for row in order["shipments"] if str(row["id"]) == subject_id)
            )
            if order["status"] in {"delivered", "cancelled"} or not source["delivery_overdue"]:
                raise ValueError("No missed delivery promise was verified")
        if issue_type == "refund_delay":
            if subject_kind != "refund":
                raise ValueError("A refund delay needs a verified refund subject")
            refund = next((row for row in order["refunds"] if str(row["id"]) == subject_id), None)
            if (
                refund is None
                or refund["status"] not in {"pending", "processing"}
                or not refund["overdue"]
            ):
                raise ValueError("No missed pending-refund promise was verified")
        payload = {
            "customer_id": self.customer_id,
            "conversation_id": str(self.conversation["id"]),
            "order_id": str(order["id"]),
            "issue_type": issue_type,
            "subject_kind": subject_kind,
            "shipment_id": subject_id if subject_kind == "shipment" else None,
            "order_item_id": subject_id if subject_kind == "order_item" else None,
            "refund_id": subject_id if subject_kind == "refund" else None,
            "title": issue_type.replace("_", " ").capitalize() + f" — {order['order_number']}",
            "source_message_id": self.message_id,
            "description": redact_payment(description),
            "operation_key": self.operation_key(f"ticket:{issue_type}:{subject_id}"),
            "expected_version": self.conversation["version"],
        }
        result = self.support.ticket(payload)
        self.conversation = result["conversation"]
        if result["action"] == "verify":
            return self.verification_result()
        return ticket_result(
            result["ticket"], self.conversation, action=result["action"], order=order
        )

    def verification_result(self) -> ToolResult:
        return ToolResult(
            status="clarification_required",
            data={
                "confirmation_id": self.conversation["confirmation_id"],
                "question": self.conversation["confirmation_question"],
            },
        )

    def escalate_to_human(
        self, *, reason: str, summary: str, shipment_id: str | None = None
    ) -> dict:
        self.conversation = self.support.handoff(
            {
                "customer_id": self.customer_id,
                "conversation_id": str(self.conversation["id"]),
                "reason": reason,
                "shipment_id": shipment_id,
                "summary": redact_payment(summary),
                "source_message_id": self.message_id,
                "operation_key": self.operation_key("handoff"),
                "expected_version": self.conversation["version"],
            }
        )
        return self.conversation
