"""PostgreSQL integration tests are opt-in and roll every test transaction back."""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ecommerce_api.commerce import service
from ecommerce_api.commerce.models import Order
from ecommerce_api.config import Settings
from ecommerce_api.database import get_session, make_engine, schema_ready
from ecommerce_api.main import create_app


@pytest.fixture
def allow_security(monkeypatch):
    """Business-flow tests never contact Gemini."""
    from ecommerce_api.ai.security import SecurityClassifier, SecurityVerdict

    def allow(self, text, history):
        return SecurityVerdict(decision="ALLOW", category="support", reason_code="legitimate")

    monkeypatch.setattr(SecurityClassifier, "classify", allow)


@pytest.fixture(scope="session")
def pg_engine(request: pytest.FixtureRequest) -> Iterator[Engine]:
    if not request.config.getoption("--postgres"):
        pytest.skip("Use --postgres with the local .env to run actual PostgreSQL integration tests")
    settings = Settings()
    if not settings.database_configured:
        pytest.fail("Load the local .env through uv before running --postgres")
    engine = make_engine(settings, migration=True)
    if not schema_ready(engine):
        engine.dispose()
        pytest.fail("Run ecommerce-db upgrade and seed before integration tests")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def pg_session(pg_engine: Engine) -> Iterator[Session]:
    with pg_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def commerce_client(pg_session: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    placed_at = pg_session.scalar(select(Order.placed_at).where(Order.order_number == "DEMO-1001"))
    if placed_at is None:
        pytest.fail("Seed demo records before running the scenario tests")
    reference_time = placed_at + timedelta(days=1)
    monkeypatch.setattr(service, "current_time", lambda: reference_time)
    application = create_app(Settings(environment="test"))

    def transaction_session() -> Iterator[Session]:
        yield pg_session

    application.dependency_overrides[get_session] = transaction_session
    with TestClient(application) as client:
        yield client
