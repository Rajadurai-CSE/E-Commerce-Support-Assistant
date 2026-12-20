"""Versioned operational endpoints for the human support backend."""

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from support_api import __version__
from support_api.database import schema_ready

router = APIRouter(prefix="/api/v1", tags=["Operations"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["support"] = "support"
    version: str = __version__


@router.get("/health", response_model=HealthResponse, summary="Check process liveness")
async def health() -> HealthResponse:
    """Report API liveness without claiming database or external-service readiness."""
    return HealthResponse()


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: Literal["support"] = "support"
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
