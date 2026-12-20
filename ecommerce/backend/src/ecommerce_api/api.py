"""Versioned operational endpoints; business endpoints arrive in later modules."""

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ecommerce_api import __version__
from ecommerce_api.database import schema_ready

router = APIRouter(prefix="/api/v1", tags=["Operations"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["ecommerce"] = "ecommerce"
    version: str = __version__


@router.get("/health", response_model=HealthResponse, summary="Check process liveness")
async def health() -> HealthResponse:
    """Report API liveness without claiming database or external-service readiness."""
    return HealthResponse()


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: Literal["ecommerce"] = "ecommerce"
    database: Literal["connected", "not_configured", "unavailable"]
    schema_status: Literal["ready", "not_ready"]


@router.get(
    "/ready", response_model=ReadinessResponse, responses={503: {"model": ReadinessResponse}}
)
def ready(request: Request, response: Response) -> ReadinessResponse:
    engine = request.app.state.database_engine
    if engine is None:
        response.status_code = 503
        return ReadinessResponse(
            status="not_ready", database="not_configured", schema_status="not_ready"
        )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        migrated = schema_ready(engine)
    except SQLAlchemyError:
        response.status_code = 503
        return ReadinessResponse(
            status="not_ready", database="unavailable", schema_status="not_ready"
        )
    response.status_code = 200 if migrated else 503
    return ReadinessResponse(
        status="ready" if migrated else "not_ready",
        database="connected",
        schema_status="ready" if migrated else "not_ready",
    )
