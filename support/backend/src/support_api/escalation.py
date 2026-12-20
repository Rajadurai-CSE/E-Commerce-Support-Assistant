"""Authoritative ticket response and live-support decisions. No model or I/O."""

from datetime import datetime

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
    if case:
        if case.priority_reason:
            return case.priority_reason
        if response_status(case, at) == "overdue":
            return "response_overdue"
    return None


TICKET_CHECKS = {
    "missing_item": "Have you checked the delivered package and confirmed the item is missing?",
    "damaged_product": "Can you confirm the product arrived damaged?",
    "wrong_product": "Can you confirm you received a different product from the one ordered?",
    "duplicate_payment": "Do you recognize this purchase and see two charges for it?",
}

LIVE_CHECKS = {
    "delivered_not_received": (
        "Have you checked the delivery location and with "
        "your household and still cannot find the parcel?"
    ),
    "payment_fraud": "Do you confirm you did not authorize this payment?",
    "unauthorized_order": "Do you confirm you did not authorize this order?",
    "account_compromise": "Do you suspect someone else has accessed your account?",
    "suspected_fraud": "Do you want to report suspected fraud to a support agent?",
    "customer_requested": "Would you like to join the live support queue?",
    "overdue_ticket": "Would you like live help with this overdue ticket?",
}
