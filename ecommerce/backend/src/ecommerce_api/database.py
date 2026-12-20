"""Lazy PostgreSQL engine, request sessions, and explicit database readiness."""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import Depends, HTTPException, Request
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import Session

from ecommerce_api.config import Settings


def make_engine(settings: Settings, *, migration: bool = False) -> Engine:
    return create_engine(
        settings.database_url(migration=migration),
        connect_args={
            "connect_timeout": settings.db_connect_timeout,
            "sslmode": settings.db_sslmode,
            "options": "-c timezone=UTC",
        },
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=5,
        hide_parameters=True,
    )


def get_session(request: Request) -> Iterator[Session]:
    engine: Engine | None = request.app.state.database_engine
    if engine is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "database_not_configured", "message": "Database is not configured."},
        )
    with Session(engine) as session:
        yield session


DatabaseSession = Annotated[Session, Depends(get_session)]


def schema_ready(engine: Engine) -> bool:
    """Readiness requires the migrated schema, not just an open TCP connection."""
    from ecommerce_api.commerce.models import Base

    with engine.connect() as connection:
        inspector = inspect(connection)
        actual = set(inspector.get_table_names(schema="commerce"))
        expected = {table.name for table in Base.metadata.tables.values()}
        if not expected.issubset(actual) or "alembic_version" not in actual:
            return False
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        expected_revision = ScriptDirectory.from_config(config).get_current_head()
        return (
            connection.scalar(text("SELECT version_num FROM commerce.alembic_version"))
            == expected_revision
        )
