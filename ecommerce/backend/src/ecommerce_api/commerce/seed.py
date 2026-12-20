"""Deterministic fictional source scenarios. Re-running preserves existing records."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ecommerce_api.commerce.catalog import ADDITIONAL_PRODUCTS, CATEGORY_REVIEW_TEXT
from ecommerce_api.commerce.integrity import validate_source_integrity
from ecommerce_api.commerce.models import (
    Base,
    Customer,
    CustomerAddress,
    CustomerPaymentMethod,
    Order,
    OrderItem,
    Product,
    ProductReview,
    Refund,
    Seller,
    Shipment,
    ShipmentEvent,
    ShipmentItem,
)


def demo_id(key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"ecommerce-rag-ai:demo:{key}")


def build_records(anchor: datetime) -> dict[type[Base], list[dict[str, Any]]]:
    records = {
        model: []
        for model in (
            Customer,
            CustomerAddress,
            CustomerPaymentMethod,
            Seller,
            Product,
            Order,
            OrderItem,
            Shipment,
            ShipmentItem,
            ShipmentEvent,
            Refund,
            ProductReview,
        )
    }

    def at(days: float) -> datetime:
        return anchor + timedelta(days=days)

    for key, name, usid in (("aarav", "Aarav Demo", "DEMO-001"), ("maya", "Maya Demo", "DEMO-002")):
        records[Customer].append(dict(id=demo_id(f"customer:{key}"), usid=usid, display_name=name))
        records[CustomerAddress].append(
            dict(
                id=demo_id(f"address:{key}"),
                customer_id=demo_id(f"customer:{key}"),
                label="Home (fictional)",
                recipient_name=name,
                address_line1="12 Fictional Demo Lane",
                address_line2="Portfolio sample address",
                city="Bengaluru",
                region="Karnataka",
                postal_code="560001",
                country_code="IN",
                is_default=True,
            )
        )
        records[CustomerPaymentMethod].append(
            dict(
                id=demo_id(f"payment:{key}"),
                customer_id=demo_id(f"customer:{key}"),
                method_type="demo_card",
                display_label="Demo card ending 4242",
                card_brand="Demo Visa",
                card_last4="4242",
                expiry_month=12,
                expiry_year=2035,
                is_default=True,
            )
        )
    records[CustomerAddress].append(
        dict(
            id=demo_id("address:aarav-work"),
            customer_id=demo_id("customer:aarav"),
            label="Work (fictional)",
            recipient_name="Aarav Demo",
            address_line1="7 Example Office Road",
            address_line2=None,
            city="Bengaluru",
            region="Karnataka",
            postal_code="560002",
            country_code="IN",
            is_default=False,
        )
    )
    records[CustomerPaymentMethod].append(
        dict(
            id=demo_id("payment:aarav-cod"),
            customer_id=demo_id("customer:aarav"),
            method_type="cash_on_delivery",
            display_label="Cash on delivery (demo)",
            card_brand=None,
            card_last4=None,
            expiry_month=None,
            expiry_year=None,
            is_default=False,
        )
    )

    for key, name, average, count in (
        ("urban", "Urban Weave Demo", "4.50", 128),
        ("trail", "Trail Step Demo", "4.20", 64),
        ("new", "New Leaf Demo", None, 0),
    ):
        records[Seller].append(
            dict(
                id=demo_id(f"seller:{key}"),
                name=name,
                description="Fictional portfolio seller.",
                rating_average=average,
                rating_count=count,
            )
        )

    catalog = (
        (
            "light-jeans",
            "urban",
            "JEANS-LB-32",
            "Light-blue straight-fit jeans",
            "jeans",
            149900,
            {"color": "light blue", "fit": "straight", "size": "32", "material": "cotton denim"},
        ),
        (
            "dark-jeans",
            "urban",
            "JEANS-DK-32",
            "Dark-blue slim-fit jeans",
            "jeans",
            159900,
            {"color": "dark blue", "fit": "slim", "size": "32", "material": "stretch denim"},
        ),
        (
            "tee",
            "urban",
            "TEE-WH-M",
            "White cotton T-shirt",
            "tshirts",
            59900,
            {"color": "white", "fit": "regular", "size": "M", "material": "cotton"},
        ),
        (
            "shoes",
            "trail",
            "SHOE-GR-9",
            "Grey walking shoes",
            "shoes",
            249900,
            {"color": "grey", "size": "9", "material": "mesh"},
        ),
        (
            "jacket",
            "trail",
            "JACKET-GN-M",
            "Green rain jacket",
            "jackets",
            299900,
            {"color": "green", "fit": "regular", "size": "M", "material": "polyester"},
        ),
        (
            "tote",
            "new",
            "TOTE-BG",
            "Beige everyday tote",
            "bags",
            39900,
            {"color": "beige", "material": "cotton canvas"},
        ),
    )
    catalog = (*catalog, *ADDITIONAL_PRODUCTS)
    products = {}
    for key, seller, sku, title, category, price, attributes in catalog:
        product = dict(
            id=demo_id(f"product:{key}"),
            seller_id=demo_id(f"seller:{seller}"),
            sku=sku,
            title=title,
            description=f"{title}. Fictional catalog specifications for the portfolio demo.",
            category=category,
            brand="Demo Collection",
            attributes=attributes,
            unit_price_minor=price,
            currency="INR",
            is_active=True,
        )
        products[key] = product
        records[Product].append(product)

    def add_order(
        number: str, owner: str, status: str, keys: list[str], placed: float, deadline: float
    ) -> None:
        address = next(
            row for row in records[CustomerAddress] if row["id"] == demo_id(f"address:{owner}")
        )
        records[Order].append(
            dict(
                id=demo_id(f"order:{number}"),
                order_number=number,
                customer_id=demo_id(f"customer:{owner}"),
                status=status,
                shipping_address_id=address["id"],
                payment_method_id=demo_id(f"payment:{owner}"),
                shipping_address_snapshot={
                    field: address[field]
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
                    "method_type": "demo_card",
                    "display_label": "Demo card ending 4242",
                    "card_last4": "4242",
                },
                payment_status="simulated_paid",
                currency="INR",
                total_minor=sum(products[key]["unit_price_minor"] for key in keys),
                promised_delivery_at=at(deadline),
                placed_at=at(placed),
            )
        )
        for key in keys:
            product = products[key]
            records[OrderItem].append(
                dict(
                    id=demo_id(f"item:{number}:{key}"),
                    order_id=demo_id(f"order:{number}"),
                    product_id=product["id"],
                    seller_id=product["seller_id"],
                    sku_snapshot=product["sku"],
                    title_snapshot=product["title"],
                    attributes_snapshot=product["attributes"].copy(),
                    quantity=1,
                    unit_price_minor=product["unit_price_minor"],
                )
            )

    add_order("DEMO-1001", "aarav", "shipped", ["dark-jeans"], -1, 2)
    add_order("DEMO-1002", "aarav", "shipped", ["jacket"], -12, -4)
    add_order("DEMO-1003", "aarav", "delivered", ["light-jeans"], -12, -8)
    add_order("DEMO-1004", "aarav", "delivered", ["shoes"], -5, -1)
    add_order("DEMO-1005", "aarav", "shipped", ["tee", "dark-jeans"], -3, 3)
    add_order("DEMO-1006", "aarav", "delivered", ["tee"], -20, -15)
    add_order("DEMO-1007", "aarav", "delivered", ["tee", "tote"], -9, -4)
    add_order("DEMO-1008", "maya", "delivered", ["shoes"], -10, -5)

    def add_shipment(
        number: str,
        suffix: str,
        keys: list[str],
        status: str,
        shipped: float,
        updated: float,
        deadline: float,
    ) -> None:
        shipment_id = demo_id(f"shipment:{number}:{suffix}")
        records[Shipment].append(
            dict(
                id=shipment_id,
                order_id=demo_id(f"order:{number}"),
                carrier="Demo Courier",
                tracking_number=f"TRACK-{number}-{suffix}",
                status=status,
                promised_delivery_at=at(deadline),
                shipped_at=at(shipped),
                delivered_at=at(updated) if status == "delivered" else None,
            )
        )
        for key in keys:
            records[ShipmentItem].append(
                dict(
                    shipment_id=shipment_id,
                    order_item_id=demo_id(f"item:{number}:{key}"),
                    order_id=demo_id(f"order:{number}"),
                    quantity=1,
                )
            )
        records[ShipmentEvent].append(
            dict(
                id=demo_id(f"event:{number}:{suffix}:shipped"),
                shipment_id=shipment_id,
                event_type="in_transit",
                occurred_at=at(shipped),
                description="Parcel handed to the fictional carrier.",
                location="Demo origin hub",
            )
        )
        records[ShipmentEvent].append(
            dict(
                id=demo_id(f"event:{number}:{suffix}:latest"),
                shipment_id=shipment_id,
                event_type=status,
                occurred_at=at(updated),
                description="Marked delivered by the fictional carrier."
                if status == "delivered"
                else "Parcel scanned at the fictional sorting hub.",
                location="Demo destination hub",
            )
        )

    add_shipment("DEMO-1001", "A", ["dark-jeans"], "in_transit", -0.8, -0.5, 2)
    add_shipment("DEMO-1002", "A", ["jacket"], "in_transit", -10, -6, -4)
    add_shipment("DEMO-1003", "A", ["light-jeans"], "delivered", -11, -8, -8)
    add_shipment("DEMO-1004", "A", ["shoes"], "delivered", -4, -1, -1)
    add_shipment("DEMO-1005", "A", ["tee"], "delivered", -2, -0.5, 1)
    add_shipment("DEMO-1005", "B", ["dark-jeans"], "in_transit", -1, -0.5, 3)
    add_shipment("DEMO-1006", "A", ["tee"], "delivered", -19, -15, -15)
    add_shipment("DEMO-1007", "A", ["tee", "tote"], "delivered", -8, -4, -4)
    add_shipment("DEMO-1008", "A", ["shoes"], "delivered", -9, -5, -5)

    for number, product_key, status, requested, promised, completed in (
        ("DEMO-1003", "light-jeans", "pending", -6, -3, None),
        ("DEMO-1006", "tee", "completed", -7, -4, -3),
    ):
        records[Refund].append(
            dict(
                id=demo_id(f"refund:{number}"),
                order_id=demo_id(f"order:{number}"),
                order_item_id=demo_id(f"item:{number}:{product_key}"),
                amount_minor=products[product_key]["unit_price_minor"],
                status=status,
                requested_at=at(requested),
                promised_by=at(promised),
                completed_at=at(completed) if completed is not None else None,
                reference=f"DEMO-REFUND-{number}",
            )
        )

    for owner, key, order, rating, title, body in (
        (
            "aarav",
            "light-jeans",
            "DEMO-1003",
            3,
            "Color good; fit tighter than expected",
            "The light blue color matched the listing. The waist felt tighter than my usual size, "
            "so I requested a refund.",
        ),
        (
            "maya",
            "light-jeans",
            None,
            4,
            "Comfortable denim",
            "Comfortable for everyday use. After several washes the color faded a little. "
            "This fictional review is not linked to a verified purchase.",
        ),
        (
            "aarav",
            "tee",
            "DEMO-1005",
            4,
            "Soft for daily wear",
            "The cotton feels soft and the fit is regular. "
            "The collar loosened slightly after washing.",
        ),
        (
            "maya",
            "shoes",
            "DEMO-1008",
            5,
            "Comfortable for walking",
            "The mesh feels breathable on short walks. "
            "I have not used these long enough to judge long-term durability.",
        ),
    ):
        records[ProductReview].append(
            dict(
                id=demo_id(f"review:{owner}:{key}"),
                product_id=products[key]["id"],
                customer_id=demo_id(f"customer:{owner}"),
                order_item_id=demo_id(f"item:{order}:{key}") if order else None,
                rating=rating,
                title=title,
                body=body,
                published_at=at(-0.25),
            )
        )
    for index, (key, _, _, _, category, _, attributes) in enumerate(ADDITIONAL_PRODUCTS):
        for reviewer_index, owner in enumerate(("aarav", "maya")):
            opinion = CATEGORY_REVIEW_TEXT[category][reviewer_index]
            records[ProductReview].append(
                dict(
                    id=demo_id(f"review:{owner}:{key}"),
                    product_id=products[key]["id"],
                    customer_id=demo_id(f"customer:{owner}"),
                    order_item_id=None,
                    rating=3 + ((index + reviewer_index) % 3),
                    title="Comfortable everyday choice"
                    if reviewer_index == 0
                    else "A few things to consider",
                    body=f"I tried the {attributes['color']} version. {opinion} "
                    "This fictional source review is not linked to a verified purchase.",
                    published_at=at(-0.5 - ((index + reviewer_index) % 5)),
                )
            )
    return records


def seed_demo(session: Session) -> dict[str, int]:
    """The caller owns the transaction; no deletion, reset, or overwrite is performed."""
    first_placed = session.scalar(select(Order.placed_at).where(Order.order_number == "DEMO-1001"))
    anchor = (
        first_placed + timedelta(days=1)
        if first_placed
        else datetime.now(UTC).replace(microsecond=0)
    )
    records = build_records(anchor)
    for model, rows in records.items():
        keys = [column.name for column in model.__table__.primary_key]
        session.execute(insert(model).values(rows).on_conflict_do_nothing(index_elements=keys))
    session.flush()
    validate_source_integrity(session)
    return {
        model.__tablename__: session.scalar(select(func.count()).select_from(model)) or 0
        for model in records
    }
