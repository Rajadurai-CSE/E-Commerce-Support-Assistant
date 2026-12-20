"""Real PostgreSQL tests in an owned temporary schema; requires setup-account DDL.

The original support migrations are checked first. Each test still rolls back its
transaction, and the session fixture drops only the unique schema that it created.
Persisted demo conversations and the operator's live slot are never changed.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from support_api import service
from support_api.commerce_client import get_commerce
from support_api.config import Settings
from support_api.database import get_session, make_engine, schema_ready
from support_api.main import create_app
from support_api.models import Agent, Base


def identifier(key: str) -> UUID:
    return uuid5(NAMESPACE_URL, "support-tests:" + key)


CUSTOMER = identifier("customer")
OTHER_CUSTOMER = identifier("other-customer")
LATE_ORDER = identifier("late-order")
DELIVERED_ORDER = identifier("delivered-order")
REFUND_ORDER = identifier("refund-order")
ONTIME_ORDER = identifier("ontime-order")


class FakeCommerce:
    def __init__(self, timestamp: datetime):
        self.timestamp = timestamp

    def get_customer(self, customer_id):
        if customer_id not in (CUSTOMER, OTHER_CUSTOMER):
            raise HTTPException(404, detail={"code": "not_found", "message": "Customer not found."})
        return {"id": str(customer_id), "display_name": "Fictional Test Customer"}

    def get_order(self, customer_id, order_id):
        if customer_id != CUSTOMER or order_id not in (
            LATE_ORDER,
            DELIVERED_ORDER,
            REFUND_ORDER,
            ONTIME_ORDER,
        ):
            raise HTTPException(404, detail={"code": "not_found", "message": "Order not found."})
        delivered = order_id in (DELIVERED_ORDER, REFUND_ORDER)
        promise = (
            self.timestamp + timedelta(days=2)
            if order_id == ONTIME_ORDER
            else self.timestamp - timedelta(days=2)
        )
        return {
            "id": str(order_id),
            "customer_id": str(CUSTOMER),
            "order_number": "TEST-ORDER",
            "payment_status": "simulated_paid",
            "status": "delivered" if delivered else "shipped",
            "promised_delivery_at": promise.isoformat(),
            "shipments": [
                {
                    "id": str(identifier(f"shipment:{order_id}")),
                    "status": "delivered" if delivered else "in_transit",
                    "items": [{"order_item_id": str(identifier(f"item:{order_id}"))}],
                    "promised_delivery_at": promise.isoformat(),
                }
            ],
            "items": [{"id": str(identifier(f"item:{order_id}")), "quantity": 1}],
            "refunds": [
                {
                    "id": str(identifier("refund")),
                    "status": "pending",
                    "promised_by": (self.timestamp - timedelta(days=1)).isoformat(),
                }
            ]
            if order_id == REFUND_ORDER
            else [],
        }


@pytest.fixture(scope="session")
def support_settings() -> Settings:
    path = Path(__file__).resolve().parents[1] / ".env"
    return Settings(_env_file=path, environment="test", live_wait_seconds=2)


@pytest.fixture(scope="session")
def support_engine(request: pytest.FixtureRequest, support_settings: Settings) -> Iterator[Engine]:
    if not request.config.getoption("--postgres"):
        pytest.skip("Use --postgres to run real support database integration tests")
    if not support_settings.database_configured:
        pytest.fail("Support PostgreSQL settings are missing")
    engine = make_engine(support_settings)
    if not schema_ready(engine):
        engine.dispose()
        pytest.fail("Apply support-db upgrade and seed first")
    schema = "support_test_" + uuid4().hex
    created = False
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        isolated_engine = engine.execution_options(schema_translate_map={"support": schema})
        Base.metadata.create_all(isolated_engine)
        yield isolated_engine
    finally:
        try:
            if created:
                with engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()


@pytest.fixture
def support_session(support_engine: Engine) -> Iterator[Session]:
    with support_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        session.execute(
            insert(Agent)
            .values(
                id=service.DEFAULT_AGENT_ID, display_name="Support team", availability="available"
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def support_clock(monkeypatch: pytest.MonkeyPatch):
    value = [datetime.now(UTC)]
    monkeypatch.setattr(service, "now", lambda: value[0])
    return value


@pytest.fixture
def support_client(
    support_session: Session, support_settings: Settings, support_clock
) -> Iterator[TestClient]:
    application = create_app(support_settings)

    def session_override():
        yield support_session

    application.dependency_overrides[get_session] = session_override
    application.dependency_overrides[get_commerce] = lambda: FakeCommerce(support_clock[0])
    with TestClient(application) as client:
        yield client
