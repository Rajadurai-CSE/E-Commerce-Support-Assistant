"""Public read contracts; credentials and internal ORM state are never serialized."""

from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class CustomerRead(Record):
    id: UUID
    usid: str
    display_name: str


class AddressRead(Record):
    id: UUID
    label: str
    recipient_name: str
    address_line1: str
    address_line2: str | None
    city: str
    region: str
    postal_code: str
    country_code: str
    is_default: bool


class PaymentMethodRead(Record):
    id: UUID
    method_type: Literal["demo_card", "cash_on_delivery"]
    display_label: str
    card_brand: str | None
    card_last4: str | None
    expiry_month: int | None
    expiry_year: int | None
    is_default: bool


class SellerRead(Record):
    id: UUID
    name: str
    description: str | None
    rating_average: float | None
    rating_count: int


class ProductRead(Record):
    id: UUID
    seller_id: UUID
    sku: str
    title: str
    description: str
    category: str
    brand: str | None
    attributes: dict[str, Any]
    unit_price_minor: int
    currency: str
    rating_average: float | None = None
    review_count: int = 0


class ReviewRead(Record):
    id: UUID
    product_id: UUID
    author_name: str
    rating: int
    title: str | None
    body: str
    published_at: datetime
    verified_purchase: bool


class OrderRead(Record):
    id: UUID
    order_number: str
    status: Literal["placed", "processing", "shipped", "delivered", "cancelled"]
    payment_status: Literal["simulated_paid", "simulated_pending"]
    currency: str
    total_minor: int
    promised_delivery_at: datetime | None
    placed_at: datetime
    delivery_overdue: bool = False


class OrderSummary(OrderRead):
    item_titles: list[str]


class OrderItemRead(Record):
    id: UUID
    product_id: UUID
    seller_id: UUID
    sku_snapshot: str
    title_snapshot: str
    attributes_snapshot: dict[str, Any]
    quantity: int
    unit_price_minor: int


class ShipmentItemRead(Record):
    order_item_id: UUID
    quantity: int


class ShipmentEventRead(Record):
    id: UUID
    event_type: str
    occurred_at: datetime
    description: str
    location: str | None


class ShipmentRead(Record):
    id: UUID
    carrier: str | None
    tracking_number: str | None
    status: str
    promised_delivery_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    delivery_overdue: bool = False
    items: list[ShipmentItemRead]
    events: list[ShipmentEventRead]


class RefundRead(Record):
    id: UUID
    order_item_id: UUID | None
    amount_minor: int
    status: str
    requested_at: datetime
    promised_by: datetime | None
    completed_at: datetime | None
    reference: str | None
    overdue: bool = False


class OrderDetail(OrderRead):
    customer_id: UUID
    shipping_address_snapshot: dict[str, Any]
    payment_snapshot: dict[str, Any]
    items: list[OrderItemRead]
    shipments: list[ShipmentRead]
    refunds: list[RefundRead]
    snapshot_at: datetime


class CheckoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    quantity: int = Field(ge=1, le=10, strict=True)


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shipping_address_id: UUID
    payment_method_id: UUID
    items: list[CheckoutItem] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def unique_products(self) -> Self:
        if len({item.product_id for item in self.items}) != len(self.items):
            raise ValueError("Each product may appear only once in the checkout")
        return self
