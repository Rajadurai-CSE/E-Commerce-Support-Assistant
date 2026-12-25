"""Application factory and ASGI entry point for the e-commerce backend."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from anyio import create_task_group
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from ecommerce_api import __version__
from ecommerce_api.ai.retention import run_cleanup
from ecommerce_api.ai.routes import router as ai_router
from ecommerce_api.api import router
from ecommerce_api.commerce.routes import router as commerce_router
from ecommerce_api.config import Environment, Settings
from ecommerce_api.database import make_engine
from ecommerce_api.logging_config import RequestLoggingMiddleware, configure_logging
from ecommerce_api.support_client import SupportClient, SupportError


class ServiceInfo(BaseModel):
    service: Literal["ecommerce"] = "ecommerce"
    version: str = __version__
    environment: Environment
    docs_url: str = "/docs"
    health_url: str = "/api/v1/health"
    readiness_url: str = "/api/v1/ready"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an isolated app; callers can inject settings without modifying globals."""
    resolved_settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        with configure_logging(resolved_settings):
            logger = logging.getLogger(__name__)
            logger.info(
                "service.started",
                extra={
                    "fields": {
                        "environment": resolved_settings.environment,
                        "model": resolved_settings.llm_model,
                        "model_configured": resolved_settings.google_api_key is not None,
                        "log_model_responses": resolved_settings.log_model_responses,
                        "log_file": resolved_settings.log_file,
                    }
                },
            )
            engine = (
                make_engine(resolved_settings) if resolved_settings.database_configured else None
            )
            application.state.database_engine = engine
            application.state.settings = resolved_settings
            support = SupportClient(
                resolved_settings.support_api_url, resolved_settings.support_timeout_seconds
            )
            application.state.support_client = support
            try:
                async with create_task_group() as workers:
                    if engine is not None and resolved_settings.environment != "test":
                        workers.start_soon(run_cleanup, engine, resolved_settings, support)
                    try:
                        yield
                    finally:
                        workers.cancel_scope.cancel()
            finally:
                support.close()
                if engine is not None:
                    engine.dispose()
                logger.info("service.stopped")

    application = FastAPI(
        title="Still Commerce API",
        version=__version__,
        description=(
            "Still storefront, dummy payments, and embedded AI/human customer care. "
            "Select a customer using GET /api/v1/customers. "
            "Prices are integer minor currency units. "
            "Support is an independent backend; customer interactions remain on this website."
        ),
        lifespan=lifespan,
    )
    application.include_router(router)
    application.include_router(commerce_router)
    application.include_router(ai_router)
    application.add_middleware(RequestLoggingMiddleware)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default errors echo rejected request values, including payment data.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
                    for error in exc.errors()
                ]
            },
        )

    @application.exception_handler(SupportError)
    async def support_error(request: Request, exc: SupportError) -> JSONResponse:
        logging.getLogger(__name__).warning(
            "support.request_failed",
            extra={"fields": {"status_code": exc.status_code, "error_code": exc.code}},
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        # Raw driver messages can contain connection details or query parameters.
        logging.getLogger(__name__).warning("Database operation failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "database_unavailable",
                    "message": "Database unavailable. Check configuration and migrations.",
                }
            },
        )

    @application.get("/api/v1", response_model=ServiceInfo, tags=["Operations"])
    async def service_info() -> ServiceInfo:
        return ServiceInfo(environment=resolved_settings.environment)

    frontend = Path(__file__).resolve().parents[3] / "frontend"
    application.mount("/assets", StaticFiles(directory=frontend, check_dir=False), name="assets")

    @application.get("/", include_in_schema=False)
    async def storefront():
        return FileResponse(frontend / "index.html")

    return application


app = create_app()
