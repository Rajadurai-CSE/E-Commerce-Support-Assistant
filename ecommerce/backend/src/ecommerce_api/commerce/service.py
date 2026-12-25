"""Read services and factual overdue calculations; no model or support imports."""

from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ecommerce_api.commerce import repository
from ecommerce_api.commerce.models import Customer, Order, OrderItem, Product
from ecommerce_api.commerce.schemas import (
    OrderDetail,
    OrderItemRead,
    OrderRead,
    OrderSummary,
    Page,
    ProductRead,
    RefundRead,
    ShipmentEventRead,
    ShipmentItemRead,
    ShipmentRead,
)


def missing(resource: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "not_found", "message": f"{resource} was not found."},
    )


def require_customer(session: Session, customer_id: UUID) -> Customer:
    customer = session.get(Customer, customer_id)
    if customer is None:
        raise missing("Customer")
    return customer


def require_product(session: Session, product_id: UUID) -> Product:
    product = session.get(Product, product_id)
    if product is None or not product.is_active:
        raise missing("Product")
    return product


def count_query(session: Session, query) -> int:
    return session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0


def current_time() -> datetime:
    """Use a replaceable clock so seeded-scenario tests remain stable as real days pass."""
    return datetime.now(UTC)


def product_read(row) -> ProductRead:
    product, count, average = row
    return ProductRead.model_validate(product).model_copy(
        update={
            "review_count": count or 0,
            "rating_average": round(float(average), 2) if average is not None else None,
        }
    )


def order_read(order: Order, now: datetime) -> OrderRead:
    overdue = (
        order.status not in {"delivered", "cancelled"}
        and order.promised_delivery_at is not None
        and order.promised_delivery_at < now
    )
    return OrderRead.model_validate(order).model_copy(update={"delivery_overdue": overdue})


def list_customer_orders(
    session: Session, customer_id: UUID, *, limit: int, offset: int
) -> Page[OrderSummary]:
    """Use one ownership filter and clock for the storefront and assistant."""
    require_customer(session, customer_id)
    query = (
        select(Order)
        .where(Order.customer_id == customer_id)
        .order_by(Order.placed_at.desc(), Order.id)
    )
    now = current_time()
    orders = list(session.scalars(query.limit(limit).offset(offset)))
    titles = defaultdict(list)
    if orders:
        for order_id, title in session.execute(
            select(OrderItem.order_id, OrderItem.title_snapshot)
            .where(OrderItem.order_id.in_([order.id for order in orders]))
            .order_by(OrderItem.sku_snapshot, OrderItem.id)
        ):
            titles[order_id].append(title)
    return Page[OrderSummary](
        items=[
            OrderSummary(**order_read(row, now).model_dump(), item_titles=titles[row.id])
            for row in orders
        ],
        total=count_query(session, query),
        limit=limit,
        offset=offset,
    )


def get_order_detail(session: Session, customer_id: UUID, order_id: UUID) -> OrderDetail:
    require_customer(session, customer_id)
    order = repository.customer_order(session, customer_id, order_id)
    if order is None:
        raise missing("Order")
    records = repository.order_records(session, order.id)
    now = current_time()
    items_by_shipment = defaultdict(list)
    events_by_shipment = defaultdict(list)
    for allocation in records["allocations"]:
        items_by_shipment[allocation.shipment_id].append(
            ShipmentItemRead.model_validate(allocation)
        )
    for event in records["events"]:
        events_by_shipment[event.shipment_id].append(ShipmentEventRead.model_validate(event))
    shipments = []
    for shipment in records["shipments"]:
        deadline = shipment.promised_delivery_at or order.promised_delivery_at
        overdue = (
            order.status != "cancelled"
            and shipment.status != "delivered"
            and deadline is not None
            and deadline < now
        )
        shipments.append(
            ShipmentRead(
                id=shipment.id,
                carrier=shipment.carrier,
                tracking_number=shipment.tracking_number,
                status=shipment.status,
                promised_delivery_at=shipment.promised_delivery_at,
                shipped_at=shipment.shipped_at,
                delivered_at=shipment.delivered_at,
                delivery_overdue=overdue,
                items=items_by_shipment[shipment.id],
                events=events_by_shipment[shipment.id],
            )
        )
    refunds = []
    for refund in records["refunds"]:
        overdue = (
            refund.status in {"pending", "processing"}
            and refund.promised_by is not None
            and refund.promised_by < now
        )
        refunds.append(RefundRead.model_validate(refund).model_copy(update={"overdue": overdue}))
    return OrderDetail(
        **order_read(order, now).model_dump(),
        customer_id=order.customer_id,
        shipping_address_snapshot=order.shipping_address_snapshot,
        payment_snapshot=order.payment_snapshot,
        items=[OrderItemRead.model_validate(item) for item in records["items"]],
        shipments=shipments,
        refunds=refunds,
        snapshot_at=now,
    )
