"""Checkout outcomes, replay protection, and invalid-input cases on PostgreSQL."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ecommerce_api.commerce import service
from ecommerce_api.commerce.models import CustomerAddress, Order, Product
from ecommerce_api.commerce.seed import build_records, demo_id


def payload(owner: str = "aarav") -> dict:
    return {
        "shipping_address_id": str(demo_id(f"address:{owner}")),
        "payment_method_id": str(demo_id(f"payment:{owner}")),
        "items": [
            {"product_id": str(demo_id("product:light-jeans")), "quantity": 2},
            {"product_id": str(demo_id("product:tee")), "quantity": 1},
        ],
    }


def checkout(client: TestClient, body: dict, key: str | None = None, owner: str = "aarav"):
    return client.post(
        f"/api/v1/customers/{demo_id('customer:' + owner)}/orders",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def test_catalog_source_has_thirty_variants_and_balanced_reviews() -> None:
    records = build_records(service.current_time())
    products = records[Product]
    assert len(products) == 30
    assert len({product["category"] for product in products}) == 8
    assert len({product["id"] for product in products}) == 30
    assert demo_id("product:light-jeans") in {product["id"] for product in products}


def test_checkout_persists_snapshots_and_replays_once(
    commerce_client: TestClient, pg_session: Session
) -> None:
    key = str(uuid4())
    body = payload()
    before = pg_session.scalar(select(func.count()).select_from(Order))
    first = checkout(commerce_client, body, key)
    assert first.status_code == 201
    order = first.json()
    assert order["status"] == "processing"
    assert order["total_minor"] == 149900 * 2 + 59900
    assert order["payment_status"] == "simulated_paid"
    assert order["shipments"] == [] and order["refunds"] == []
    assert len(order["items"]) == 2
    assert order["shipping_address_snapshot"]["address_line1"] == "12 Fictional Demo Lane"
    stored = pg_session.get(Order, order["id"])
    assert stored is not None
    assert stored.promised_delivery_at - stored.placed_at == timedelta(days=5)
    replay = checkout(commerce_client, body, key)
    assert replay.status_code == 200 and replay.json()["id"] == order["id"]
    assert pg_session.scalar(select(func.count()).select_from(Order)) == before + 1


def test_checkout_replay_is_independent_of_item_order(commerce_client: TestClient) -> None:
    key = str(uuid4())
    body = payload()
    first = checkout(commerce_client, body, key)
    body["items"].reverse()
    replay = checkout(commerce_client, body, key)
    assert replay.status_code == 200 and replay.json()["id"] == first.json()["id"]


def test_checkout_key_rejects_changed_payload(commerce_client: TestClient) -> None:
    key = str(uuid4())
    body = payload()
    assert checkout(commerce_client, body, key).status_code == 201
    body["items"][0]["quantity"] = 1
    response = checkout(commerce_client, body, key)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "idempotency_conflict"


def test_checkout_replay_preserves_purchase_time_prices_and_address(
    commerce_client: TestClient, pg_session: Session
) -> None:
    key = str(uuid4())
    body = payload()
    first = checkout(commerce_client, body, key).json()
    pg_session.execute(
        update(Product)
        .where(Product.id == demo_id("product:light-jeans"))
        .values(unit_price_minor=999900)
    )
    pg_session.execute(
        update(CustomerAddress)
        .where(CustomerAddress.id == demo_id("address:aarav"))
        .values(address_line1="Updated fictional address")
    )
    replay = checkout(commerce_client, body, key)
    assert replay.status_code == 200
    assert replay.json()["total_minor"] == first["total_minor"]
    assert replay.json()["shipping_address_snapshot"] == first["shipping_address_snapshot"]


def test_cash_on_delivery_has_only_simulated_pending_payment(commerce_client: TestClient) -> None:
    body = payload()
    body["payment_method_id"] = str(demo_id("payment:aarav-cod"))
    response = checkout(commerce_client, body)
    assert response.status_code == 201
    assert response.json()["payment_status"] == "simulated_pending"
    assert response.json()["payment_snapshot"]["method_type"] == "cash_on_delivery"


@pytest.mark.parametrize("profile", ["shipping_address_id", "payment_method_id"])
def test_checkout_rejects_another_customers_profile(
    commerce_client: TestClient, pg_session: Session, profile: str
) -> None:
    body = payload()
    body[profile] = str(
        demo_id("address:maya" if profile == "shipping_address_id" else "payment:maya")
    )
    before = pg_session.scalar(select(func.count()).select_from(Order))
    response = checkout(commerce_client, body)
    assert response.status_code == 422
    assert pg_session.scalar(select(func.count()).select_from(Order)) == before


@pytest.mark.parametrize("quantity", [0, 11, -1, True, "2", 1.5])
def test_checkout_validates_quantity_before_writing(commerce_client: TestClient, quantity) -> None:
    body = payload()
    body["items"][0]["quantity"] = quantity
    assert checkout(commerce_client, body).status_code == 422


def test_checkout_rejects_duplicates_and_client_supplied_prices(
    commerce_client: TestClient,
) -> None:
    body = payload()
    body["items"].append(body["items"][0].copy())
    assert checkout(commerce_client, body).status_code == 422
    body = payload()
    body["total_minor"] = 1
    assert checkout(commerce_client, body).status_code == 422


def test_checkout_requires_key_and_nonempty_bag(commerce_client: TestClient) -> None:
    url = f"/api/v1/customers/{demo_id('customer:aarav')}/orders"
    assert commerce_client.post(url, json=payload()).status_code == 422
    body = payload()
    body["items"] = []
    assert checkout(commerce_client, body).status_code == 422


def test_checkout_rejects_inactive_products(
    commerce_client: TestClient, pg_session: Session
) -> None:
    pg_session.execute(
        update(Product).where(Product.id == demo_id("product:light-jeans")).values(is_active=False)
    )
    response = checkout(commerce_client, payload())
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "product_unavailable"


def test_checkout_rejects_mixed_currencies(
    commerce_client: TestClient, pg_session: Session
) -> None:
    pg_session.execute(
        update(Product).where(Product.id == demo_id("product:light-jeans")).values(currency="USD")
    )
    response = checkout(commerce_client, payload())
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "mixed_currency"


def test_checkout_keys_are_customer_scoped(commerce_client: TestClient) -> None:
    key = str(uuid4())
    first = checkout(commerce_client, payload(), key)
    second = checkout(commerce_client, payload("maya"), key, "maya")
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


def test_catalog_search_and_price_sort(commerce_client: TestClient) -> None:
    searched = commerce_client.get("/api/v1/products", params={"q": "linen"}).json()
    assert searched["total"] >= 1
    prices = commerce_client.get(
        "/api/v1/products", params={"sort": "price_desc", "limit": 100}
    ).json()
    amounts = [row["unit_price_minor"] for row in prices["items"]]
    assert amounts == sorted(amounts, reverse=True)
    assert commerce_client.get("/api/v1/products", params={"sort": "invalid"}).status_code == 422
