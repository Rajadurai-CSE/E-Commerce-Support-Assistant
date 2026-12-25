"""Backend-authored guidance and projections. No retrieved text becomes an instruction."""

from ecommerce_guardrails import sanitize_value

from ecommerce_api.ai.tool_contracts import Evidence, ToolError, ToolName, ToolResult


def available_tools(conversation: dict) -> list[ToolName]:
    if conversation.get("mode") != "ai":
        return []
    names: list[ToolName] = ["list_customer_orders", "view_order_details", "search_policies"]
    if conversation.get("ticket_id"):
        names.append("get_ticket_details")
    else:
        names.append("create_support_ticket")
    names.append("escalate_to_human")
    return names


def failure(code: str, message: str, *, denied: bool = False) -> ToolResult:
    return ToolResult(
        status="denied" if denied else "error",
        error=ToolError(code=code, message=message),
        guidance=["Do not claim success or infer missing facts."],
    )


def item_scope(order: dict, item_id: str) -> dict | None:
    """Limit all downstream reads and action candidates to one purchased line."""
    items = [row for row in order["items"] if row["id"] == item_id]
    if len(items) != 1:
        return None
    shipments = []
    for shipment in order["shipments"]:
        allocations = [a for a in shipment["items"] if a["order_item_id"] == item_id]
        if allocations:
            shipments.append({**shipment, "items": allocations})
    return {
        **order,
        "selected_order_item_id": item_id,
        "items": items,
        "shipments": shipments,
        "refunds": [row for row in order["refunds"] if row.get("order_item_id") == item_id],
        "delivery_overdue": any(row["delivery_overdue"] for row in shipments),
    }


def order_result(order: dict) -> ToolResult:
    evidence = [Evidence(kind="order", id=order["id"])]
    guidance = ["Use recorded dates and statuses. A lookup alone changes nothing."]
    for key, kind in (("items", "order_item"), ("shipments", "shipment"), ("refunds", "refund")):
        evidence.extend(Evidence(kind=kind, id=row["id"]) for row in order[key])
    if order["status"] == "cancelled":
        guidance.append("Explain the cancellation. Do not promise delivery.")
    elif len(order["shipments"]) > 1:
        guidance.append("Match the item to its parcel before explaining split deliveries.")
    if any(row["overdue"] for row in order["refunds"]):
        guidance.append("Distinguish an overdue refund from completed payment.")
    if order["delivery_overdue"] or any(row["delivery_overdue"] for row in order["shipments"]):
        guidance.append("Check the relevant parcel promise. Do not invent a revised date.")
    # Internal customer identifiers and payment/address snapshots never enter the tool result.
    fields = (
        "id",
        "selected_order_item_id",
        "order_number",
        "status",
        "placed_at",
        "currency",
        "total_minor",
        "promised_delivery_at",
        "delivery_overdue",
        "items",
        "shipments",
        "refunds",
        "snapshot_at",
    )
    data = {key: order[key] for key in fields if key in order}
    return ToolResult(
        status="success", data={"order": sanitize_value(data)}, evidence=evidence, guidance=guidance
    )


def ticket_result(
    ticket: dict, conversation: dict, *, action: str | None = None, order: dict | None = None
) -> ToolResult:
    """One projection for public reads and the backend's mandatory ticket operations."""
    fields = (
        "id",
        "ticket_number",
        "issue_type",
        "status",
        "response_status",
        "response_due_at",
        "remaining_minutes",
        "progress_at",
    )
    public = {key: ticket[key] for key in fields if key in ticket}
    result = order_result(order) if order else ToolResult(status="success")
    guidance = ["Report the ticket number and current status."]
    if action:
        result.data["ticket_action"] = action
        guidance.append(
            {
                "created": "Explain that the ticket was created.",
                "reused": "Refer to the existing case. Do not claim a new ticket was opened.",
                "reopened": "Explain that the existing ticket was reopened.",
            }[action]
        )
        if ticket["issue_type"] in {"delivery_delay", "refund_delay"}:
            guidance.append("Explain the missed promise without inventing a replacement date.")
    response = ticket["response_status"]
    if response == "overdue":
        guidance.append("Explain the missed response deadline. No new deadline was promised.")
    elif response == "updated":
        guidance.append("Point to the posted support update. The initial response is satisfied.")
    elif response == "pending" and ticket.get("response_due_at"):
        guidance.append("Give the saved response deadline and remaining time.")
    allowed = available_tools(conversation)
    if conversation.get("escalation_eligible"):
        guidance.append("Offer a choice. Only an explicit customer request permits a transfer.")
    elif response == "pending":
        guidance.append("Encourage waiting for an update. Do not offer immediate escalation.")
    return ToolResult(
        status="success",
        data={
            **result.data,
            "ticket": sanitize_value(public),
            "escalation_eligible": bool(conversation.get("escalation_eligible")),
        },
        evidence=[*result.evidence, Evidence(kind="ticket", id=ticket["id"])],
        guidance=guidance,
        allowed_actions=allowed,
        completed_actions=[f"ticket_{action}"] if action else [],
    )
