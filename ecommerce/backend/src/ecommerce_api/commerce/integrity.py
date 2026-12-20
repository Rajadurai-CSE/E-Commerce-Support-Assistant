"""Cross-row business checks used before committing source-data imports."""

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from ecommerce_api.commerce.models import (
    Order,
    OrderItem,
    ProductReview,
    Refund,
    Shipment,
    ShipmentEvent,
    ShipmentItem,
)


def validate_source_integrity(session: Session) -> None:
    """Reject inconsistent imports; row-level checks/FKs remain enforced by PostgreSQL."""
    orders = {row.id: row for row in session.scalars(select(Order))}
    items = {row.id: row for row in session.scalars(select(OrderItem))}
    shipments = {row.id: row for row in session.scalars(select(Shipment))}
    allocations = list(session.scalars(select(ShipmentItem)))
    line_totals = Counter()
    allocated = Counter()
    delivered = Counter()
    for item in items.values():
        line_totals[item.order_id] += item.quantity * item.unit_price_minor
    for order in orders.values():
        if order.total_minor != line_totals[order.id]:
            raise ValueError("An order total does not match its purchase lines")
    for allocation in allocations:
        allocated[allocation.order_item_id] += allocation.quantity
        if shipments[allocation.shipment_id].status == "delivered":
            delivered[allocation.order_item_id] += allocation.quantity
    for item in items.values():
        if allocated[item.id] > item.quantity:
            raise ValueError("Shipment allocation exceeds the purchased quantity")
        if orders[item.order_id].status == "delivered" and delivered[item.id] != item.quantity:
            raise ValueError("A delivered order contains undelivered source allocations")

    refund_totals = Counter()
    item_refunds = Counter()
    for refund in session.scalars(select(Refund)):
        if refund.status != "failed":
            refund_totals[refund.order_id] += refund.amount_minor
            if refund.order_item_id:
                item_refunds[refund.order_item_id] += refund.amount_minor
    for order in orders.values():
        if refund_totals[order.id] > order.total_minor:
            raise ValueError("Refund allocations exceed the order amount")
    for item in items.values():
        if item_refunds[item.id] > item.quantity * item.unit_price_minor:
            raise ValueError("Refund allocations exceed the purchased line amount")

    for review in session.scalars(select(ProductReview)):
        if review.order_item_id is not None:
            item = items[review.order_item_id]
            if (
                item.product_id != review.product_id
                or orders[item.order_id].customer_id != review.customer_id
                or delivered[item.id] < 1
            ):
                raise ValueError("A verified review does not match a delivered customer purchase")

    latest_events = {}
    for event in session.scalars(
        select(ShipmentEvent).order_by(ShipmentEvent.occurred_at, ShipmentEvent.id)
    ):
        latest_events[event.shipment_id] = event
    for shipment in shipments.values():
        latest = latest_events.get(shipment.id)
        if latest is not None and latest.event_type != shipment.status:
            raise ValueError("Shipment summary disagrees with its latest tracking event")
