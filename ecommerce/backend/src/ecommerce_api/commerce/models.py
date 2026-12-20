"""The twelve commerce tables. Support and retrieval schemas are later modules."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        schema="commerce",
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        },
    )


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Entity(Timestamps):
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class Customer(Entity, Base):
    __tablename__ = "customers"
    usid: Mapped[str] = mapped_column(String(40), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))


class CustomerAddress(Entity, Base):
    __tablename__ = "customer_addresses"
    __table_args__ = (
        UniqueConstraint("id", "customer_id"),
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_code"),
        Index(
            "uq_customer_default_address",
            "customer_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.customers.id"), index=True)
    label: Mapped[str] = mapped_column(String(40))
    recipient_name: Mapped[str] = mapped_column(String(120))
    address_line1: Mapped[str] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(80))
    region: Mapped[str] = mapped_column(String(80))
    postal_code: Mapped[str] = mapped_column(String(20))
    country_code: Mapped[str] = mapped_column(String(2))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerPaymentMethod(Entity, Base):
    __tablename__ = "customer_payment_methods"
    __table_args__ = (
        UniqueConstraint("id", "customer_id"),
        CheckConstraint("method_type IN ('demo_card', 'cash_on_delivery')", name="method_type"),
        CheckConstraint(
            "(method_type = 'demo_card' AND card_brand IS NOT NULL "
            "AND card_last4 ~ '^[0-9]{4}$' AND card_last4 IS NOT NULL "
            "AND expiry_month BETWEEN 1 AND 12 AND expiry_month IS NOT NULL "
            "AND expiry_year BETWEEN 2000 AND 2200 AND expiry_year IS NOT NULL) OR "
            "(method_type = 'cash_on_delivery' AND card_brand IS NULL AND card_last4 IS NULL "
            "AND expiry_month IS NULL AND expiry_year IS NULL)",
            name="display_profile",
        ),
        Index(
            "uq_customer_default_payment",
            "customer_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.customers.id"), index=True)
    method_type: Mapped[str] = mapped_column(String(24))
    display_label: Mapped[str] = mapped_column(String(100))
    card_brand: Mapped[str | None] = mapped_column(String(30))
    card_last4: Mapped[str | None] = mapped_column(String(4))
    expiry_month: Mapped[int | None] = mapped_column(Integer)
    expiry_year: Mapped[int | None] = mapped_column(Integer)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class Seller(Entity, Base):
    __tablename__ = "sellers"
    __table_args__ = (
        CheckConstraint("rating_count >= 0", name="rating_count"),
        CheckConstraint(
            "(rating_count = 0 AND rating_average IS NULL) OR "
            "(rating_count > 0 AND rating_average IS NOT NULL AND rating_average BETWEEN 1 AND 5)",
            name="rating_summary",
        ),
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    rating_average: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    rating_count: Mapped[int] = mapped_column(Integer, default=0)


class Product(Entity, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("id", "seller_id"),
        CheckConstraint("unit_price_minor >= 0", name="price"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("jsonb_typeof(attributes) = 'object'", name="attributes_object"),
    )
    seller_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.sellers.id"), index=True)
    sku: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(60), index=True)
    brand: Mapped[str | None] = mapped_column(String(80))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Order(Entity, Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("customer_id", "checkout_key"),
        CheckConstraint(
            "(checkout_key IS NULL AND checkout_fingerprint IS NULL) OR "
            "(checkout_key IS NOT NULL AND checkout_fingerprint IS NOT NULL)",
            name="checkout_metadata",
        ),
        ForeignKeyConstraint(
            ["shipping_address_id", "customer_id"],
            ["commerce.customer_addresses.id", "commerce.customer_addresses.customer_id"],
        ),
        ForeignKeyConstraint(
            ["payment_method_id", "customer_id"],
            [
                "commerce.customer_payment_methods.id",
                "commerce.customer_payment_methods.customer_id",
            ],
        ),
        CheckConstraint(
            "status IN ('placed', 'processing', 'shipped', 'delivered', 'cancelled')", name="status"
        ),
        CheckConstraint(
            "payment_status IN ('simulated_paid', 'simulated_pending')", name="payment_status"
        ),
        CheckConstraint("total_minor >= 0", name="total"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint(
            "jsonb_typeof(shipping_address_snapshot) = 'object'", name="address_snapshot"
        ),
        CheckConstraint("jsonb_typeof(payment_snapshot) = 'object'", name="payment_snapshot"),
    )
    order_number: Mapped[str] = mapped_column(String(40), unique=True)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(24))
    shipping_address_id: Mapped[UUID] = mapped_column()
    payment_method_id: Mapped[UUID] = mapped_column()
    shipping_address_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payment_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payment_status: Mapped[str] = mapped_column(String(24))
    currency: Mapped[str] = mapped_column(String(3))
    total_minor: Mapped[int] = mapped_column(BigInteger)
    promised_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    checkout_key: Mapped[UUID | None] = mapped_column()
    checkout_fingerprint: Mapped[str | None] = mapped_column(String(64))


class OrderItem(Entity, Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("id", "order_id"),
        ForeignKeyConstraint(
            ["product_id", "seller_id"], ["commerce.products.id", "commerce.products.seller_id"]
        ),
        CheckConstraint("quantity > 0", name="quantity"),
        CheckConstraint("unit_price_minor >= 0", name="price"),
        CheckConstraint("jsonb_typeof(attributes_snapshot) = 'object'", name="attributes_snapshot"),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.orders.id"), index=True)
    product_id: Mapped[UUID] = mapped_column()
    seller_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.sellers.id"))
    sku_snapshot: Mapped[str] = mapped_column(String(60))
    title_snapshot: Mapped[str] = mapped_column(String(200))
    attributes_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)


class Shipment(Entity, Base):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("id", "order_id"),
        CheckConstraint(
            "status IN ('pending', 'in_transit', 'out_for_delivery', 'delivered', 'exception')",
            name="status",
        ),
        CheckConstraint(
            "(status = 'delivered') = (delivered_at IS NOT NULL)", name="delivery_time"
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.orders.id"), index=True)
    carrier: Mapped[str | None] = mapped_column(String(80))
    tracking_number: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24))
    promised_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShipmentItem(Timestamps, Base):
    __tablename__ = "shipment_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shipment_id", "order_id"], ["commerce.shipments.id", "commerce.shipments.order_id"]
        ),
        ForeignKeyConstraint(
            ["order_item_id", "order_id"],
            ["commerce.order_items.id", "commerce.order_items.order_id"],
        ),
        CheckConstraint("quantity > 0", name="quantity"),
    )
    shipment_id: Mapped[UUID] = mapped_column(primary_key=True)
    order_item_id: Mapped[UUID] = mapped_column(primary_key=True)
    order_id: Mapped[UUID] = mapped_column()
    quantity: Mapped[int] = mapped_column(Integer)


class ShipmentEvent(Entity, Base):
    __tablename__ = "shipment_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('pending', 'in_transit', 'out_for_delivery', 'delivered', 'exception')",
            name="event_type",
        ),
    )
    shipment_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.shipments.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(24))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    description: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(120))


class Refund(Entity, Base):
    __tablename__ = "refunds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_item_id", "order_id"],
            ["commerce.order_items.id", "commerce.order_items.order_id"],
        ),
        CheckConstraint("amount_minor > 0", name="amount"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')", name="status"
        ),
        CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="completion_time"
        ),
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.orders.id"), index=True)
    order_item_id: Mapped[UUID | None] = mapped_column()
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(24))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    promised_by: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reference: Mapped[str | None] = mapped_column(String(80))


class ProductReview(Entity, Base):
    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint("customer_id", "product_id"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="rating"),
        CheckConstraint("length(trim(body)) > 0", name="body"),
    )
    product_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.products.id"), index=True)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.customers.id"))
    order_item_id: Mapped[UUID | None] = mapped_column(ForeignKey("commerce.order_items.id"))
    rating: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
