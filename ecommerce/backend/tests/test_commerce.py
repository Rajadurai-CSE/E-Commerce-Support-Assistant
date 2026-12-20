"""Read actual PostgreSQL records and test invariants inside rollback-only transactions."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ecommerce_api.commerce.integrity import validate_source_integrity
from ecommerce_api.commerce.models import (
    CustomerAddress,
    CustomerPaymentMethod,
    Order,
    ProductReview,
    Seller,
    ShipmentItem,
)
from ecommerce_api.commerce.seed import demo_id, seed_demo
from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine


def order_url(number: str, customer: str = "aarav") -> str:
    return (
        f"/api/v1/customers/{demo_id('customer:' + customer)}/orders/{demo_id('order:' + number)}"
    )


def test_catalog_filter_and_derived_ratings(commerce_client: TestClient) -> None:
    response = commerce_client.get(
        "/api/v1/products", params={"category": "jeans", "color": "light blue", "fit": "straight"}
    )
    assert response.status_code == 200
    result = response.json()
    assert result["total"] == 1
    assert result["items"][0]["sku"] == "JEANS-LB-32"
    assert result["items"][0]["review_count"] == 2
    assert result["items"][0]["rating_average"] == 3.5
    assert result["items"][0]["currency"] == "INR"


def test_pagination_and_filter_values_are_not_sql(commerce_client: TestClient) -> None:
    first = commerce_client.get("/api/v1/products", params={"limit": 2}).json()
    second = commerce_client.get("/api/v1/products", params={"limit": 2, "offset": 2}).json()
    assert first["total"] == second["total"] == 30
    assert {row["id"] for row in first["items"]}.isdisjoint(row["id"] for row in second["items"])
    assert (
        commerce_client.get("/api/v1/products", params={"color": "' OR 1=1 --"}).json()["total"]
        == 0
    )
    assert commerce_client.get("/api/v1/products", params={"limit": 1000}).status_code == 422


def test_customer_identity_and_profiles(commerce_client: TestClient) -> None:
    customers = commerce_client.get("/api/v1/customers").json()["items"]
    assert {row["usid"] for row in customers} == {"DEMO-001", "DEMO-002"}
    base = f"/api/v1/customers/{demo_id('customer:aarav')}"
    addresses = commerce_client.get(base + "/addresses").json()
    payments = commerce_client.get(base + "/payment-methods").json()
    assert len(addresses) == 2 and sum(row["is_default"] for row in addresses) == 1
    assert {row["method_type"] for row in payments} == {"demo_card", "cash_on_delivery"}
    assert all(
        "password" not in row and "card_number" not in row and "cvv" not in row for row in payments
    )


def test_order_ownership_and_missing_ids(commerce_client: TestClient) -> None:
    assert commerce_client.get(order_url("DEMO-1008", "aarav")).status_code == 404
    assert commerce_client.get(order_url("DEMO-1008", "maya")).status_code == 200
    assert commerce_client.get(f"/api/v1/customers/{uuid4()}/orders").status_code == 404
    assert commerce_client.get(f"/api/v1/products/{uuid4()}").status_code == 404
    assert commerce_client.get("/api/v1/products/not-a-uuid").status_code == 422


def test_customer_order_lists_are_scoped(commerce_client: TestClient) -> None:
    aarav = commerce_client.get(f"/api/v1/customers/{demo_id('customer:aarav')}/orders").json()
    maya = commerce_client.get(f"/api/v1/customers/{demo_id('customer:maya')}/orders").json()
    assert aarav["total"] >= 7 and maya["total"] >= 1
    assert {row["id"] for row in aarav["items"]}.isdisjoint(row["id"] for row in maya["items"])


def test_migrated_database_readiness(commerce_client: TestClient) -> None:
    response = commerce_client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "ecommerce",
        "database": "connected",
        "schema_status": "ready",
    }


def test_late_delivery_has_verified_deadline_and_stale_tracking(
    commerce_client: TestClient,
) -> None:
    detail = commerce_client.get(order_url("DEMO-1002")).json()
    assert detail["delivery_overdue"] is True
    assert detail["shipments"][0]["delivery_overdue"] is True
    assert detail["shipments"][0]["status"] == "in_transit"
    assert len(detail["shipments"][0]["events"]) == 2


def test_refund_pending_vs_completed(commerce_client: TestClient) -> None:
    pending = commerce_client.get(order_url("DEMO-1003")).json()["refunds"][0]
    completed = commerce_client.get(order_url("DEMO-1006")).json()["refunds"][0]
    assert pending["status"] == "pending" and pending["overdue"] is True
    assert completed["status"] == "completed" and completed["overdue"] is False


def test_split_shipments_preserve_item_allocations(commerce_client: TestClient) -> None:
    detail = commerce_client.get(order_url("DEMO-1005")).json()
    assert len(detail["shipments"]) == 2
    assert {row["status"] for row in detail["shipments"]} == {"delivered", "in_transit"}
    assert {
        item["order_item_id"] for shipment in detail["shipments"] for item in shipment["items"]
    } == {item["id"] for item in detail["items"]}
    assert detail["delivery_overdue"] is False


def test_order_snapshots_survive_profile_changes(
    commerce_client: TestClient, pg_session: Session
) -> None:
    before = commerce_client.get(order_url("DEMO-1001")).json()
    pg_session.execute(
        update(CustomerAddress)
        .where(CustomerAddress.id == demo_id("address:aarav"))
        .values(address_line1="Changed demo address")
    )
    pg_session.execute(
        update(CustomerPaymentMethod)
        .where(CustomerPaymentMethod.id == demo_id("payment:aarav"))
        .values(display_label="Changed demo label")
    )
    after = commerce_client.get(order_url("DEMO-1001")).json()
    assert before["shipping_address_snapshot"] == after["shipping_address_snapshot"]
    assert before["payment_snapshot"] == after["payment_snapshot"]


def test_reviews_have_citations_and_purchase_provenance(commerce_client: TestClient) -> None:
    response = commerce_client.get(f"/api/v1/products/{demo_id('product:light-jeans')}/reviews")
    result = response.json()
    assert response.status_code == 200 and result["total"] == 2
    assert {row["verified_purchase"] for row in result["items"]} == {True, False}
    assert all(row["id"] and row["body"] and row["published_at"] for row in result["items"])
    assert all("order_item_id" not in row for row in result["items"])


def test_seller_unrated_state_and_seed_idempotency(
    commerce_client: TestClient, pg_session: Session
) -> None:
    sellers = commerce_client.get("/api/v1/sellers").json()["items"]
    assert any(row["rating_count"] == 0 and row["rating_average"] is None for row in sellers)
    first = seed_demo(pg_session)
    second = seed_demo(pg_session)
    assert first == second
    assert first["orders"] >= 8 and first["products"] == 30 and first["product_reviews"] == 52


@pytest.mark.parametrize(
    "statement",
    [
        update(ProductReview).values(rating=6),
        update(Seller).where(Seller.id == demo_id("seller:urban")).values(rating_count=0),
        update(CustomerPaymentMethod)
        .where(CustomerPaymentMethod.id == demo_id("payment:aarav"))
        .values(card_last4="12X4"),
        update(Order)
        .where(Order.order_number == "DEMO-1001")
        .values(shipping_address_id=demo_id("address:maya")),
    ],
)
def test_database_rejects_invalid_ratings_profiles_and_ownership(
    pg_session: Session, statement
) -> None:
    with pytest.raises(IntegrityError), pg_session.begin_nested():
        pg_session.execute(statement)


def test_cross_row_overallocation_is_rejected(pg_session: Session) -> None:
    pg_session.add(
        ShipmentItem(
            shipment_id=demo_id("shipment:DEMO-1005:B"),
            order_item_id=demo_id("item:DEMO-1005:tee"),
            order_id=demo_id("order:DEMO-1005"),
            quantity=1,
        )
    )
    pg_session.flush()
    with pytest.raises(ValueError, match="allocation exceeds"):
        validate_source_integrity(pg_session)


def test_false_verified_purchase_is_rejected(pg_session: Session) -> None:
    pg_session.execute(
        update(ProductReview)
        .where(ProductReview.id == demo_id("review:maya:light-jeans"))
        .values(order_item_id=demo_id("item:DEMO-1003:light-jeans"))
    )
    with pytest.raises(ValueError, match="verified review"):
        validate_source_integrity(pg_session)


def test_owned_commerce_tables_were_migrated(pg_engine: Engine) -> None:
    with pg_engine.connect() as connection:
        tables = set(inspect(connection).get_table_names(schema="commerce"))
        assert {"customers", "orders", "products", "product_reviews", "alembic_version"} <= tables


def test_optional_runtime_role_permissions(pg_engine: Engine) -> None:
    settings = Settings()
    if settings.app_db_user != "commerce_app":
        pytest.skip(
            "Optional commerce_app provisioning was not approved; "
            "runtime uses local setup credentials"
        )
    engine = make_engine(settings)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_user")) == "commerce_app"
            assert (
                connection.scalar(
                    text("SELECT has_schema_privilege(current_user, 'commerce', 'USAGE')")
                )
                is True
            )
            assert (
                connection.scalar(
                    text("SELECT has_table_privilege(current_user, 'commerce.customers', 'SELECT')")
                )
                is True
            )
            assert (
                connection.scalar(
                    text("SELECT has_table_privilege(current_user, 'commerce.customers', 'INSERT')")
                )
                is False
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT rolcreatedb OR rolcreaterole OR rolsuper "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                )
                is False
            )
    finally:
        engine.dispose()
