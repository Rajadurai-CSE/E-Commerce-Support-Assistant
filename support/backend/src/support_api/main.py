"""Application factory and ASGI entry point for the human support backend."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from support_api import __version__
from support_api.api import router
from support_api.commerce_client import CommerceClient
from support_api.config import Environment, Settings
from support_api.database import make_engine
from support_api.logging_config import RequestLoggingMiddleware, configure_logging
from support_api.routes import router as support_router


class ServiceInfo(BaseModel):
    service: Literal["support"] = "support"
    version: str = __version__
    environment: Environment
    docs_url: str = "/docs"
    health_url: str = "/api/v1/health"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an isolated app without importing or starting the e-commerce backend."""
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
                        "log_file": resolved_settings.log_file,
                    }
                },
            )
            engine = (
                make_engine(resolved_settings) if resolved_settings.database_configured else None
            )
            application.state.database_engine = engine
            application.state.settings = resolved_settings
            application.state.commerce_client = CommerceClient(resolved_settings.commerce_api_url)
            try:
                yield
            finally:
                if engine is not None:
                    engine.dispose()
                logger.info("service.stopped")

    application = FastAPI(
        title="Still Support API",
        version=__version__,
        description=(
            "Still support workspace: manual ticket claims, one live conversation, "
            "customer conversation history, asynchronous updates, and notifications. "
            "No operator login."
        ),
        lifespan=lifespan,
    )
    application.include_router(router)
    application.include_router(support_router)
    application.add_middleware(RequestLoggingMiddleware)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
                    for error in exc.errors()
                ]
            },
        )

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logging.getLogger(__name__).warning(
            "Support database operation failed: %s", type(exc).__name__
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "database_unavailable",
                    "message": "Support database unavailable. Check migrations and configuration.",
                }
            },
        )

    @application.get("/api/v1", response_model=ServiceInfo, tags=["Operations"])
    async def service_info() -> ServiceInfo:
        return ServiceInfo(environment=resolved_settings.environment)

    frontend = Path(__file__).resolve().parents[3] / "frontend"
    application.mount("/assets", StaticFiles(directory=frontend, check_dir=False), name="assets")

    @application.get("/", include_in_schema=False)
    async def workspace():
        page = frontend / "index.html"
        if page.is_file():
            return FileResponse(page)
        return JSONResponse(
            {"message": "Support workspace assets are not installed.", "docs_url": "/docs"}
        )

    return application


app = create_app()
