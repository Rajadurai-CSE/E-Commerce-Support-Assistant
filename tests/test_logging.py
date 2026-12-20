"""Logging behavior shared by the two independently packaged services."""

import importlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import SecretStr


@pytest.fixture(params=["ecommerce", "support"])
def service(request):
    package = request.param + "_api"
    return (
        importlib.import_module(package + ".config").Settings,
        importlib.import_module(package + ".main").create_app,
        importlib.import_module(package + ".logging_config"),
    )


def read_logs(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_requests_are_correlated_without_logging_payload_or_query(service, tmp_path):
    settings_type, create_app, logs = service
    path = tmp_path / "requests.log"
    settings = settings_type(environment="test", log_file=str(path), log_level="DEBUG")
    app = create_app(settings)

    @app.get("/logging-test/{item_id}")
    def endpoint(item_id: str):
        # Sync endpoint logging must inherit the ASGI request context.
        logging.getLogger(logs.__package__).info("endpoint.test")
        return {"item": item_id}

    with TestClient(app) as client:

        def get(correlation):
            return client.get(
                "/logging-test/private-value?key=private-query",
                headers={"X-Request-ID": correlation},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(get, ["first-request", "second-request"]))
        assert [row.headers["X-Request-ID"] for row in responses] == [
            "first-request",
            "second-request",
        ]
        generated = client.get("/api/v1/health", headers={"X-Request-ID": "invalid value!"})
        assert len(generated.headers["X-Request-ID"]) == 32

    rows = read_logs(path)
    assert not any(row["message"].startswith("http.request_") for row in rows)
    assert {row["request_id"] for row in rows if row["message"] == "endpoint.test"} == {
        "first-request",
        "second-request",
    }
    assert "private-value" not in path.read_text()
    assert "private-query" not in path.read_text()
    assert logs.request_id.get() == "-"


@pytest.mark.parametrize("status", [200, 201, 204, 304])
def test_successful_requests_are_silent_even_in_debug(service, tmp_path, status):
    settings_type, create_app, _ = service
    path = tmp_path / "success.log"
    app = create_app(settings_type(environment="test", log_file=str(path), log_level="DEBUG"))

    @app.get("/logging-poll")
    def poll():
        return Response(status_code=status)

    with TestClient(app) as client:
        for _ in range(3):
            response = client.get("/logging-poll")
            assert response.status_code == status
            assert response.headers["X-Request-ID"]
    assert not any(row["message"].startswith("http.request_") for row in read_logs(path))


@pytest.mark.parametrize("status,level", [(404, "WARNING"), (503, "ERROR")])
def test_http_failures_retain_status_route_timing_and_correlation(service, tmp_path, status, level):
    settings_type, create_app, _ = service
    path = tmp_path / "failure.log"
    app = create_app(settings_type(environment="test", log_file=str(path), log_level="WARNING"))

    @app.get("/logging-failure/{item_id}")
    def fail(item_id: str):
        raise HTTPException(status_code=status, detail="private-detail")

    with TestClient(app) as client:
        response = client.get(
            "/logging-failure/private-id?key=private-query", headers={"X-Request-ID": "failed-poll"}
        )
    assert response.status_code == status
    failures = [row for row in read_logs(path) if row["message"] == "http.request_failed"]
    assert len(failures) == 1
    event = failures[0]
    assert event["level"] == level and event["status_code"] == status
    assert event["route"] == "/logging-failure/{item_id}" and event["duration_ms"] >= 0
    assert event["request_id"] == response.headers["X-Request-ID"] == "failed-poll"
    assert all(
        value not in path.read_text() for value in ("private-detail", "private-id", "private-query")
    )


def test_logs_rotate_redact_and_restore_handlers(service, tmp_path):
    settings_type, _, logs = service
    path = tmp_path / "rotated.log"
    settings = settings_type(
        environment="test",
        log_file=str(path),
        log_max_bytes=1024,
        log_backup_count=2,
        db_password=SecretStr("secret-database-password"),
    )
    logger = logging.getLogger(logs.__package__)
    handlers = logger.handlers[:]
    level = logger.level
    with logs.configure_logging(settings):
        for _ in range(25):
            logger.info(
                "diagnostic",
                extra={
                    "fields": {
                        "nested": [
                            "secret-database-password",
                            "https://provider.test?key=hidden-key",
                        ],
                    }
                },
            )
    assert logger.handlers == handlers and logger.level == level
    files = list(tmp_path.glob("rotated.log*"))
    assert len(files) == 3
    for file in files:
        contents = file.read_text(encoding="utf-8")
        assert "secret-database-password" not in contents and "hidden-key" not in contents
        assert "[REDACTED]" in contents
        assert all(row["message"] == "diagnostic" for row in read_logs(file))


def test_unhandled_errors_log_a_safe_category(service, tmp_path):
    settings_type, create_app, _ = service
    path = tmp_path / "errors.log"
    app = create_app(settings_type(environment="test", log_file=str(path)))

    @app.get("/logging-error")
    def fail():
        raise RuntimeError("sensitive-request-data")

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/logging-error", headers={"X-Request-ID": "error-id"}).status_code == 500
    rows = read_logs(path)
    error = next(row for row in rows if row["message"] == "http.request_failed")
    assert len([row for row in rows if row["message"] == "http.request_failed"]) == 1
    assert error["error_type"] == "RuntimeError" and error["request_id"] == "error-id"
    assert error["level"] == "ERROR" and error["status_code"] == 500
    assert error["route"] == "/logging-error" and error["duration_ms"] >= 0
    assert "sensitive-request-data" not in path.read_text()


def test_console_only_and_log_level(service, capsys):
    settings_type, _, logs = service
    settings = settings_type(environment="test", log_file="", log_level="WARNING")
    with logs.configure_logging(settings):
        logger = logging.getLogger(logs.__package__)
        logger.info("hidden")
        logger.warning("visible")
    rows = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert [row["message"] for row in rows] == ["visible"]
