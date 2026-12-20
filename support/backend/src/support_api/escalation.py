"""Authoritative ticket response and live-support decisions. No model or I/O."""

from datetime import datetime

from ecommerce_guardrails.signals import (
    confirms_checks as confirms_checks,
)
from ecommerce_guardrails.signals import (
    declines_connection as declines_connection,
)
from ecommerce_guardrails.signals import (
    fraud_report as fraud_report,
)
from ecommerce_guardrails.signals import (
    human_request,
)

from support_api.models import Conversation, Ticket


def response_status(case: Ticket, at: datetime) -> str:
    if case.status == "resolved":
        return "resolved"
    if case.progress_at:
        return "updated"
    if case.response_due_at and at >= case.response_due_at:
        return "overdue"
    return "pending"


def eligibility(conv: Conversation, case: Ticket | None, at: datetime) -> str | None:
    """Recompute on every read and immediately before a new handoff."""
    if conv.mode != "ai" or (case and case.status == "resolved"):
        return None
    if conv.request_state == "insisted":
        return "customer_insisted"
    if case:
        if case.priority_reason:
            return case.priority_reason
        if response_status(case, at) == "overdue":
            return "response_overdue"
        if conv.request_state == "requested":
            return "customer_requested"
    return None


def request_state(conv: Conversation, intent: str, content: str) -> str | None:
    """Require a current customer signal before updating consent."""
    signal = human_request(content)
    if not signal:
        return None
    if conv.request_state in {"asked", "requested", "insisted"} or conv.escalation_choice == "wait":
        return "insisted"
    if conv.ticket_id and (signal == "refuse_wait" or intent == "refuse_wait"):
        return "insisted"
    return "requested" if conv.ticket_id else "asked"
