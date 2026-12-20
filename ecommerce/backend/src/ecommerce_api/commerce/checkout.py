"""Atomic dummy checkout with durable retry protection and server-calculated prices."""

import hashlib
import json
from datetime import timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ecommerce_api.commerce import service
from ecommerce_api.commerce.models import (
    CustomerAddress,
    CustomerPaymentMethod,
    Order,
    OrderItem,
    Product,
)
from ecommerce_api.commerce.schemas import CheckoutRequest, OrderDetail

# Still's standard checkout commitment; existing parcel-specific promises take precedence.
DEMO_DELIVERY_DAYS = 5


def request_fingerprint(payload: CheckoutRequest) -> str:
    canonical = {
        "shipping_address_id": str(payload.shipping_address_id),
        "payment_method_id": str(payload.payment_method_id),
        "items": sorted([(str(item.product_id), item.quantity) for item in payload.items]),
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def checkout_error(code: str, message: str, status: int = 409) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def place_order(
    session: Session, customer_id: UUID, payload: CheckoutRequest, request_key: UUID
) -> tuple[OrderDetail, bool]:
    """Commit one order or return its original result; the caller supplies no prices."""
    fingerprint = request_fingerprint(payload)
    lock_identity = hashlib.sha256(f"{customer_id}:{request_key}".encode()).digest()[:8]
    lock_key = int.from_bytes(lock_identity, byteorder="big", signed=True)
    try:
        # Serialize the same business operation across processes, not just within this API worker.
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        service.require_customer(session, customer_id)
        existing = session.scalar(
            select(Order).where(Order.customer_id == customer_id, Order.checkout_key == request_key)
        )
        if existing is not None:
            if existing.checkout_fingerprint != fingerprint:
                raise checkout_error(
                    "idempotency_conflict",
                    "This checkout key was already used with different items or profiles.",
                )
            order_id = existing.id
            session.commit()
            return service.get_order_detail(session, customer_id, order_id), False

        address = session.scalar(
            select(CustomerAddress).where(
                CustomerAddress.id == payload.shipping_address_id,
                CustomerAddress.customer_id == customer_id,
            )
        )
        payment = session.scalar(
            select(CustomerPaymentMethod).where(
                CustomerPaymentMethod.id == payload.payment_method_id,
                CustomerPaymentMethod.customer_id == customer_id,
            )
        )
        if address is None or payment is None:
            raise checkout_error(
                "invalid_checkout_profile",
                "Choose an address and payment method belonging to this customer.",
                422,
            )
        products = list(
            session.scalars(
                select(Product)
                .where(Product.id.in_([item.product_id for item in payload.items]))
                .order_by(Product.id)
                .with_for_update(read=True)
            )
        )
        if len(products) != len(payload.items) or any(
            not product.is_active for product in products
        ):
            raise checkout_error(
                "product_unavailable", "One or more products are no longer available."
            )
        currencies = {product.currency for product in products}
        if len(currencies) != 1:
            raise checkout_error(
                "mixed_currency", "All products in an order must use the same currency."
            )
        quantities = {item.product_id: item.quantity for item in payload.items}
        now = service.current_time()
        order_id = uuid5(NAMESPACE_URL, f"ecommerce-rag-ai:checkout:{customer_id}:{request_key}")
        order = Order(
            id=order_id,
            order_number=f"ORD-{order_id.hex[:12].upper()}",
            customer_id=customer_id,
            status="processing",
            shipping_address_id=address.id,
            payment_method_id=payment.id,
            shipping_address_snapshot={
                field: getattr(address, field)
                for field in (
                    "recipient_name",
                    "address_line1",
                    "address_line2",
                    "city",
                    "region",
                    "postal_code",
                    "country_code",
                )
            },
            payment_snapshot={
                "method_type": payment.method_type,
                "display_label": payment.display_label,
                "card_last4": payment.card_last4,
            },
            payment_status="simulated_paid"
            if payment.method_type == "demo_card"
            else "simulated_pending",
            currency=next(iter(currencies)),
            total_minor=sum(
                product.unit_price_minor * quantities[product.id] for product in products
            ),
            promised_delivery_at=now + timedelta(days=DEMO_DELIVERY_DAYS),
            placed_at=now,
            checkout_key=request_key,
            checkout_fingerprint=fingerprint,
        )
        session.add(order)
        session.flush()
        for product in products:
            session.add(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    seller_id=product.seller_id,
                    sku_snapshot=product.sku,
                    title_snapshot=product.title,
                    attributes_snapshot=product.attributes.copy(),
                    quantity=quantities[product.id],
                    unit_price_minor=product.unit_price_minor,
                )
            )
        session.commit()
        return service.get_order_detail(session, customer_id, order_id), True
    except IntegrityError:
        session.rollback()
        raise checkout_error(
            "checkout_conflict",
            "The checkout could not be completed. Refresh the products and try again.",
        ) from None
    except Exception:
        session.rollback()
        raise
