"""Parameterized read queries. Order detail uses batches rather than per-item queries."""

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ecommerce_api.commerce.models import (
    Customer,
    Order,
    OrderItem,
    Product,
    ProductReview,
    Refund,
    Shipment,
    ShipmentEvent,
    ShipmentItem,
)


def product_query(
    *, category: str | None, color: str | None, fit: str | None, q: str | None = None
):
    ratings = (
        select(
            ProductReview.product_id,
            func.count().label("review_count"),
            func.avg(ProductReview.rating).label("rating_average"),
        )
        .group_by(ProductReview.product_id)
        .subquery()
    )
    query = (
        select(Product, ratings.c.review_count, ratings.c.rating_average)
        .outerjoin(ratings, ratings.c.product_id == Product.id)
        .where(Product.is_active.is_(True))
    )
    if category:
        query = query.where(Product.category == category.strip().lower())
    if color:
        query = query.where(Product.attributes["color"].astext == color.strip().lower())
    if fit:
        query = query.where(Product.attributes["fit"].astext == fit.strip().lower())
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(
            or_(
                Product.title.ilike(pattern),
                Product.description.ilike(pattern),
                Product.category.ilike(pattern),
                Product.sku.ilike(pattern),
            )
        )
    return query


def sorted_products(query, sort: str):
    if sort == "price_asc":
        return query.order_by(Product.unit_price_minor, Product.title, Product.id)
    if sort == "price_desc":
        return query.order_by(Product.unit_price_minor.desc(), Product.title, Product.id)
    if sort == "rating":
        return query.order_by(
            query.selected_columns.rating_average.desc().nullslast(), Product.title, Product.id
        )
    return query.order_by(Product.title, Product.id)


def customer_order(session: Session, customer_id: UUID, order_id: UUID) -> Order | None:
    return session.scalar(
        select(Order).where(Order.id == order_id, Order.customer_id == customer_id)
    )


def order_options(
    session: Session, customer_id: UUID, number: str | None = None
) -> list[tuple[UUID, str]]:
    """Find a supplied number across all owned orders, or show the six most recent."""
    query = select(Order.id, Order.order_number).where(Order.customer_id == customer_id)
    if number:
        query = query.where(func.lower(Order.order_number) == number.lower())
    rows = session.execute(query.order_by(Order.placed_at.desc(), Order.id).limit(6))
    return [(row.id, row.order_number) for row in rows]


def order_records(session: Session, order_id: UUID) -> dict:
    shipments = session.scalars(
        select(Shipment).where(Shipment.order_id == order_id).order_by(Shipment.id)
    ).all()
    shipment_ids = [shipment.id for shipment in shipments]
    return {
        "items": session.scalars(
            select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.sku_snapshot)
        ).all(),
        "shipments": shipments,
        "allocations": session.scalars(
            select(ShipmentItem).where(ShipmentItem.order_id == order_id)
        ).all(),
        "events": session.scalars(
            select(ShipmentEvent)
            .where(ShipmentEvent.shipment_id.in_(shipment_ids))
            .order_by(ShipmentEvent.occurred_at, ShipmentEvent.id)
        ).all(),
        "refunds": session.scalars(
            select(Refund)
            .where(Refund.order_id == order_id)
            .order_by(Refund.requested_at, Refund.id)
        ).all(),
    }


def review_query(product_id: UUID):
    return (
        select(ProductReview, Customer.display_name)
        .join(Customer, Customer.id == ProductReview.customer_id)
        .where(ProductReview.product_id == product_id)
        .order_by(ProductReview.published_at.desc(), ProductReview.id)
    )
