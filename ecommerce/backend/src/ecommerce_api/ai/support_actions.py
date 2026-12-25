"""Resolve requested subjects against this turn's screened order evidence."""

from datetime import datetime

from ecommerce_api.ai.tool_contracts import ToolResult
from ecommerce_api.ai.tool_results import failure
from ecommerce_api.commerce.order_support import NeedsSelection, assess_delay, assess_missing_item


def request_ticket(tools, order, *, issue_type, description, item_name, reference):
    if not order or str(order["id"]) != str(tools.conversation.get("order_id")):
        return failure("missing_order", "Please select an order first.", denied=True)
    kind, identifier = "order", order["id"]
    if order.get("selected_order_item_id") and not item_name:
        item_name = order["items"][0]["title_snapshot"]
    if issue_type in {"delivery_delay", "refund_delay"}:
        match = assess_delay(order, issue_type, item_name=item_name, reference=reference)
        if isinstance(match, NeedsSelection):
            refs = ", ".join(match.references)
            return ToolResult(
                status="clarification_required",
                data={
                    "question": f"Which {match.kind} do you mean? {refs}".strip(),
                    "awaiting": f"select_{match.kind}",
                },
            )
        if not match:
            return failure("promise_not_missed", "I could not verify a missed deadline.")
        kind, identifier = match.kind, match.id
    elif issue_type in {"missing_item", "wrong_product", "damaged_product"}:
        item = assess_missing_item(order, item_name)
        if item.outcome == "choose_item":
            return ToolResult(
                status="clarification_required",
                data={"question": "Which item do you mean?", "awaiting": "ask_item"},
            )
        if item.outcome == "separate_parcel":
            return ToolResult(
                status="clarification_required",
                data={
                    "question": f"{item.title} is in a separate parcel that is still "
                    f"{item.parcel_status.replace('_', ' ')}."
                },
            )
        kind, identifier = "order_item", item.item_id
    return tools.create_support_ticket(
        order, issue_type, subject_kind=kind, subject_id=identifier, description=description
    )


def ticket_answer(result: ToolResult, *, missed_promise: bool = False) -> str:
    ticket = result.data["ticket"]
    action = result.data.get("ticket_action")
    status = (
        "being reviewed" if ticket["status"] == "in_review" else ticket["status"].replace("_", " ")
    )
    action_text = {
        "created": "created",
        "reused": "found your existing",
        "reopened": "reopened",
    }.get(action, "found")
    answer = ""
    if missed_promise:
        kind = "refund" if ticket["issue_type"] == "refund_delay" else "delivery"
        answer = f"The promised {kind} date has passed. "
    answer += f"I {action_text} ticket {ticket['ticket_number']}. It is {status}."
    response = ticket["response_status"]
    if response == "updated":
        answer += " Support has posted an update. You can read it in your ticket."
    elif response == "overdue":
        answer += (
            " The support response deadline has passed. I don't have a new confirmed response time."
        )
    elif response == "pending" and ticket.get("response_due_at"):
        due = datetime.fromisoformat(ticket["response_due_at"].replace("Z", "+00:00"))
        answer += f" Support's response is due by {due:%d %b %Y, %H:%M %Z}."
        minutes = ticket.get("remaining_minutes")
        if minutes:
            hours, mins = divmod(minutes, 60)
            answer += f" About {hours}h {mins}m remain."
    if result.data.get("escalation_eligible"):
        return answer + " Would you like to continue waiting or connect to a human agent?"
    if response == "pending":
        answer += " Please wait for an update. You can keep chatting here."
    return answer
