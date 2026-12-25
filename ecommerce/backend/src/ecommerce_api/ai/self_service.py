"""Fixed storefront operations use the same scoped registry as an agent turn."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ecommerce_api.ai.guardrails import GuardUnavailable
from ecommerce_api.ai.support_actions import ticket_answer
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.workflow import order_answer
from ecommerce_api.commerce.order_support import assess_delay
from ecommerce_api.commerce.service import get_order_detail
from ecommerce_api.support_client import SupportError

LABELS = {
    "details": "Show order details",
    "tracking": "Track delivery",
    "refund": "Check refund status",
    "missing_item": "Report a missing item",
    "ticket": "Check ticket status",
}
SUBJECTS = {
    "tracking": ("shipments", "tracking_number"),
    "refund": ("refunds", "reference"),
    "missing_item": ("items", "title_snapshot"),
}


class StoreAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["details", "tracking", "refund", "missing_item", "ticket"]
    subject_id: UUID | None = None
    request_id: UUID
    expected_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def check_subject(self):
        if self.subject_id and self.action not in SUBJECTS:
            raise ValueError("This action does not accept a subject.")
        if self.action == "missing_item" and not self.subject_id:
            raise ValueError("Choose an item.")
        return self

    def label(self, session, view: dict) -> str:
        """Never accept client-generated text on the path that skips security."""
        key = "ticket_id" if self.action == "ticket" else "order_id"
        if not view.get(key):
            raise HTTPException(
                409,
                detail={
                    "code": "selection_required",
                    "message": "Select an order or open an existing ticket first.",
                },
            )
        label = LABELS[self.action]
        if self.subject_id:
            detail = get_order_detail(session, UUID(view["customer_id"]), UUID(view["order_id"]))
            collection, _ = SUBJECTS[self.action]
            for index, row in enumerate(getattr(detail, collection), 1):
                if row.id == self.subject_id:
                    return f"{label} · {collection[:-1]} #{index}"
            raise HTTPException(
                422,
                detail={
                    "code": "invalid_subject",
                    "message": "Choose a record on the selected order.",
                },
            )
        return label


def present(result, *, missed=False):
    if result.error:
        if result.error.code == "conversation_changed":
            raise SupportError(409, result.error.code, result.error.message)
        if result.error.code == "guard_unavailable":
            raise GuardUnavailable("prompt_guard_not_ready")
        return {"answer": result.error.message, "error_code": result.error.code}
    if "ticket" in result.data:
        return {"answer": ticket_answer(result, missed_promise=missed)}
    return {"answer": result.data.get("question") or "Please check the order selection."}


def perform_action(tools, request: StoreAction, *, deadline: float | None = None) -> dict:
    registry = ToolRegistry(tools, deadline=deadline)
    action = request.action
    if action == "ticket":
        return present(registry.execute("get_ticket_details", {}))
    result = registry.execute("view_order_details", {"focus": action})
    if result.status != "success":
        return present(result)
    order = result.data["order"]
    if action == "details":
        return {"answer": order_answer(order, action)}

    collection, field = SUBJECTS[action]
    records = order[collection]
    selected = next((r for r in records if r["id"] == str(request.subject_id)), None)
    if request.subject_id and not selected:
        return {"answer": "Please refresh the order selection.", "error_code": "invalid_subject"}
    if selected:
        # Keep the exact UUID selection through assessment even if labels repeat.
        records = [selected]
        order = {**order, collection: records}
    args = {"description": LABELS[action]}
    if action == "missing_item":
        args.update(issue_type=action, item_name=selected[field])
    else:
        if len(records) > 1 and not selected:
            return {
                "answer": order_answer(order, action)
                + "\nChoose a specific record under Quick help to check for a delay."
            }
        reference = records[0].get(field) if records else None
        issue = "delivery_delay" if action == "tracking" else "refund_delay"
        answer = order_answer(order, action)
        if action == "tracking" and records and not records[0]["delivery_overdue"]:
            return {"answer": answer}
        if not assess_delay(order, issue, reference=reference) or tools.conversation.get(
            "ticket_id"
        ):
            return {"answer": answer}
        args.update(issue_type=issue, reference=reference)
    outcome = registry.execute("create_support_ticket", args, order=order)
    reply = present(outcome, missed=action != "missing_item")
    if action != "missing_item":
        reply["answer"] = answer + "\n" + reply["answer"]
    return reply
