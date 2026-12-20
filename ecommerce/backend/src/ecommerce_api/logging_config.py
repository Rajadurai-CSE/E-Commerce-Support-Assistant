"""Service-local JSON logs and request correlation, using only the standard library."""

import json
import logging
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from ecommerce_guardrails import redact_payment

request_id: ContextVar[str] = ContextVar("request_id", default="-")


def safe_text(value: object, settings, limit: int | None = None) -> str:
    text = redact_payment(str(value))
    for name in ("google_api_key", "db_password", "app_db_password"):
        secret = getattr(settings, name, None)
        if secret is not None and secret.get_secret_value():
            text = text.replace(secret.get_secret_value(), "[REDACTED]")
    text = re.sub(
        r"(?i)((?:[?&]|\b)(?:key|api_key|x-goog-api-key|password)=)[^\s&\"']+",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(r"(?i)(Bearer\s+)[\w.\-]+", r"\1[REDACTED]", text)
    if limit is not None and len(text) > limit:
        return text[:limit] + "…[truncated]"
    return text


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, settings):
        super().__init__()
        self.service = service
        self.settings = settings

    def format(self, record: logging.LogRecord) -> str:
        fields = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "request_id": request_id.get(),
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }

        def redact(value):
            if isinstance(value, dict):
                return {key: redact(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [redact(item) for item in value]
            return safe_text(value, self.settings) if isinstance(value, str) else value

        return json.dumps(redact(fields), ensure_ascii=True, default=str)


@contextmanager
def configure_logging(settings):
    """Own only this service's handlers; leave Uvicorn and other services alone."""
    service = __package__.removesuffix("_api")
    logger = logging.getLogger(__package__)
    previous_handlers, previous_level = logger.handlers[:], logger.level
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        if settings.log_file:
            path = Path(settings.log_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(
                RotatingFileHandler(
                    path,
                    maxBytes=settings.log_max_bytes,
                    backupCount=settings.log_backup_count,
                    encoding="utf-8",
                )
            )
        for handler in handlers:
            handler.setFormatter(JsonFormatter(service, settings))
        logger.handlers = handlers
        logger.setLevel(settings.log_level)
        yield
    finally:
        logger.handlers = previous_handlers
        logger.setLevel(previous_level)
        for handler in handlers:
            handler.close()


class RequestLoggingMiddleware:
    """Keep request correlation; log HTTP failures without routine polling noise."""

    def __init__(self, app):
        self.app = app
        self.logger = logging.getLogger(__name__)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")
        correlation = incoming if re.fullmatch(r"[\w\-]{1,64}", incoming, re.ASCII) else uuid4().hex
        token = request_id.set(correlation)
        started, status = perf_counter(), 500
        error_type = None

        async def send_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ] + [(b"x-request-id", correlation.encode("ascii"))]
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            try:
                if error_type is not None or status >= 400:
                    route = scope.get("route")
                    fields = {
                        "method": scope["method"],
                        "route": getattr(route, "path", "unmatched"),
                        "status_code": status,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                    }
                    if error_type is not None:
                        fields["error_type"] = error_type
                    self.logger.log(
                        logging.ERROR
                        if error_type is not None or status >= 500
                        else logging.WARNING,
                        "http.request_failed",
                        extra={"fields": fields},
                    )
            finally:
                request_id.reset(token)
