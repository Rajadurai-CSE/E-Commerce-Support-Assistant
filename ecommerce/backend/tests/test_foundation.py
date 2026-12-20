"""HTTP contracts and configuration isolation for the e-commerce foundation."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ecommerce_api import __version__
from ecommerce_api.config import Settings
from ecommerce_api.main import create_app


def test_liveness_works_without_database_or_peer_service() -> None:
    with TestClient(create_app(Settings(environment="test"))) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "ecommerce", "version": __version__}


def test_service_info_links_to_working_docs_and_health() -> None:
    with TestClient(create_app(Settings(environment="test"))) as client:
        response = client.get("/api/v1")
        assert response.status_code == 200
        info = response.json()
        assert info["service"] == "ecommerce"
        assert info["version"] == __version__
        assert info["environment"] == "test"
        assert client.get(info["docs_url"]).status_code == 200
        assert client.get(info["health_url"]).status_code == 200


def test_openapi_documents_the_typed_health_contract() -> None:
    with TestClient(create_app(Settings(environment="test"))) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "Still Commerce API"
    health = schema["paths"]["/api/v1/health"]["get"]
    response_schema = health["responses"]["200"]["content"]["application/json"]["schema"]
    assert response_schema == {"$ref": "#/components/schemas/HealthResponse"}


def test_settings_are_namespaced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECOMMERCE_ENVIRONMENT", "production")
    monkeypatch.setenv("SUPPORT_ENVIRONMENT", "test")

    assert Settings().environment == "production"


def test_invalid_environment_fails_configuration_validation() -> None:
    with pytest.raises(ValidationError, match="environment"):
        Settings(environment="typo")


def test_app_factories_keep_configuration_separate() -> None:
    with (
        TestClient(create_app(Settings(environment="test"))) as first,
        TestClient(create_app(Settings(environment="development"))) as second,
    ):
        assert first.get("/api/v1").json()["environment"] == "test"
        assert second.get("/api/v1").json()["environment"] == "development"
        assert first.get("/api/v1").json()["environment"] == "test"
