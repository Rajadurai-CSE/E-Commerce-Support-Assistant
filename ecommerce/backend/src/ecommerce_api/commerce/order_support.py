"""Read-only decisions for order support, shared by chat and structured actions.

Assessments consume a fresh, customer-scoped order detail from commerce. They use
its snapshot's overdue flags and never update a conversation or open a ticket.
"""

import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from ecommerce_api.commerce import repository


@dataclass(frozen=True)
class OrderResolution:
    status: Literal["selected", "not_found", "conflict", "choose"]
    order_id: str | None = None
    numbers: tuple[str, ...] = ()


def resolve_order(
    session: Session, customer_id: UUID, *, linked_id: str | None, number: str | None
) -> OrderResolution:
    """A linked ID comes from the case. The subsequent detail read enforces ownership."""
    number = number.strip() if number else None
    if linked_id and not number:
        return OrderResolution("selected", str(linked_id))
    options = repository.order_options(session, customer_id, number)
    if number and not options:
        return OrderResolution("not_found")
    if len(options) != 1:
        return OrderResolution("choose", numbers=tuple(label for _, label in options))
    selected = str(options[0][0])
    if linked_id and str(linked_id) != selected:
        return OrderResolution("conflict")
    return OrderResolution("selected", selected)


def _item(order: dict, name: str) -> dict | None:
    """Prefer a complete title. Never silently choose between partial matches."""

    def normalize(value: str) -> str:
        return "".join(char for char in value.casefold() if char.isalnum())

    key = normalize(name)
    if not key:
        return None
    titles = [(normalize(item["title_snapshot"]), item) for item in order["items"]]
    matches = [item for title, item in titles if title == key]
    if not matches:
        matches = [item for title, item in titles if key in title]
    return matches[0] if len(matches) == 1 else None


def _parcels(shipments: list[dict], item_id: str) -> list[dict]:
    return [
        parcel
        for parcel in shipments
        if any(row["order_item_id"] == item_id for row in parcel["items"])
    ]


@dataclass(frozen=True)
class MissingItemAssessment:
    outcome: Literal["choose_item", "separate_parcel", "check_contents"]
    title: str | None = None
    parcel_status: str | None = None
    promised_delivery_at: str | None = None
    item_id: str | None = None


def assess_missing_item(order: dict, name: str | None) -> MissingItemAssessment:
    item = _item(order, name or "")
    if item is None:
        return MissingItemAssessment("choose_item")
    parcels = _parcels(order["shipments"], item["id"])
    if parcels and all(parcel["status"] != "delivered" for parcel in parcels):
        parcel = parcels[0]
        return MissingItemAssessment(
            "separate_parcel",
            item["title_snapshot"],
            parcel["status"],
            parcel.get("promised_delivery_at") or order.get("promised_delivery_at"),
        )
    return MissingItemAssessment("check_contents", item["title_snapshot"], item_id=item["id"])


@dataclass(frozen=True)
class DelaySubject:
    kind: Literal["order", "shipment", "refund"]
    id: str


@dataclass(frozen=True)
class NeedsSelection:
    kind: Literal["shipment", "refund"]
    references: tuple[str, ...]


def assess_delay(
    order: dict,
    purpose: str,
    *,
    item_name: str | None = None,
    reference: str | None = None,
    message: str = "",
    awaiting_selection: bool = False,
) -> DelaySubject | NeedsSelection | None:
    """Select a verified missed promise only for the requested support operation.

    Match a supplied subject before filtering by lateness. An on-time parcel must
    never cause a write against a different overdue parcel in the same order.
    """
    if purpose == "refund_delay":
        kind, field, records = "refund", "reference", order["refunds"]
    elif purpose in {"order_status", "delivery_delay"}:
        if order["status"] in {"cancelled", "delivered"}:
            return None
        kind, field, records = "shipment", "tracking_number", order["shipments"]
    else:
        return None

    references = tuple(row[field] for row in records if row.get(field))
    if reference is not None:
        matched = [ref for ref in references if ref.casefold() == reference.casefold()]
    else:
        matched = [
            ref
            for ref in references
            if re.search(rf"(?<![\w-]){re.escape(ref)}(?![\w-])", message, re.IGNORECASE)
        ]
    if (reference is not None and not matched) or len(matched) > 1:
        return NeedsSelection(kind, references)
    if matched:
        records = [row for row in records if row.get(field) in matched]
    elif awaiting_selection and not item_name:
        # A bare item name can answer a clarification. Never treat an unrelated
        # reply as approval to fall back to the only remaining overdue record.
        item_name = message.strip()
        if not item_name:
            return NeedsSelection(kind, references)
    if item_name:
        item = _item(order, item_name)
        if item is None:
            return NeedsSelection(kind, references)
        if kind == "refund":
            records = [row for row in records if row.get("order_item_id") == item["id"]]
        else:
            records = _parcels(records, item["id"])
        if not records and matched:
            return NeedsSelection(kind, references)

    if kind == "refund":
        late = [
            row for row in records if row["status"] in {"pending", "processing"} and row["overdue"]
        ]
    else:
        late = [row for row in records if row["status"] != "delivered" and row["delivery_overdue"]]
        # Item-specific parcel promises take precedence over the general date.
        if (
            not late
            and not matched
            and order["delivery_overdue"]
            and (not item_name or not order["shipments"])
        ):
            return DelaySubject("order", order["id"])
    if len(late) > 1:
        return NeedsSelection(kind, tuple(row[field] for row in late if row.get(field)))
    return DelaySubject(kind, late[0]["id"]) if late else None
