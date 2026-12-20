"""Configuration and unavailable-database behavior require no live PostgreSQL instance."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import OperationalError

from ecommerce_api.config import Settings
from ecommerce_api.database import get_session
from ecommerce_api.main import create_app


def test_password_punctuation_is_preserved_without_url_encoding() -> None:
    password = "unit-password @:/%#?"
    settings = Settings(
        db_name="example",
        db_user="postgres",
        db_password=SecretStr(password),
        app_db_user=None,
        app_db_password=None,
    )
    assert settings.database_url().password == password
    assert password not in str(settings.database_url())
    assert password not in repr(settings)


def test_runtime_credentials_are_distinct_from_migration_credentials() -> None:
    settings = Settings(
        db_name="example",
        db_user="admin",
        db_password=SecretStr("admin-only"),
        app_db_user="commerce_app",
        app_db_password=SecretStr("runtime-only"),
    )
    assert settings.database_url().username == "commerce_app"
    assert settings.database_url(migration=True).username == "admin"


def test_partial_runtime_credentials_are_rejected() -> None:
    with pytest.raises(ValidationError, match="configured together"):
        Settings(app_db_user="commerce_app", app_db_password=None)


def test_validation_errors_do_not_display_secret_inputs() -> None:
    with pytest.raises(ValidationError) as error:
        Settings(db_port=0, db_password=SecretStr("private-unit-password"))
    assert "private-unit-password" not in str(error.value)


def test_missing_database_keeps_liveness_but_fails_readiness_and_reads() -> None:
    settings = Settings(
        environment="test",
        db_name=None,
        db_user=None,
        db_password=None,
        app_db_user=None,
        app_db_password=None,
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/health").status_code == 200
        ready = client.get("/api/v1/ready")
        assert ready.status_code == 503
        assert ready.json()["database"] == "not_configured"
        assert client.get("/api/v1/products").status_code == 503


def test_database_errors_are_sanitized() -> None:
    application = create_app(Settings(environment="test"))

    def unavailable_database():
        raise OperationalError(
            "private-unit-sql",
            {"password": "private-unit-password"},
            Exception("private-unit-driver-error"),
        )

    application.dependency_overrides[get_session] = unavailable_database
    with TestClient(application) as client:
        response = client.get("/api/v1/products")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "database_unavailable"
    assert "private-unit" not in response.text
