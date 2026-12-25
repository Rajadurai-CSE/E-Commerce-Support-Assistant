"""Support-only SQLAlchemy access; no commerce database imports or joins."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import Session

from support_api.config import Settings


def make_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "connect_timeout": settings.db_connect_timeout,
            "sslmode": settings.db_sslmode,
            "options": "-c timezone=UTC",
        },
    )


def get_session(request: Request) -> Iterator[Session]:
    engine = request.app.state.database_engine
    if engine is None:
        raise HTTPException(
            503,
            detail={
                "code": "database_not_configured",
                "message": "Support database is not configured.",
            },
        )
    with Session(engine) as session, session.begin():
        yield session


DatabaseSession = Annotated[Session, Depends(get_session)]


def schema_ready(engine: Engine) -> bool:
    from support_api.models import Base

    with engine.connect() as connection:
        expected = {table.name for table in Base.metadata.tables.values()}
        tables = set(inspect(connection).get_table_names(schema="support"))
        if not expected.issubset(tables) or "alembic_version" not in tables:
            return False
        return (
            connection.scalar(text("SELECT version_num FROM support.alembic_version"))
            == "0005_general_chat_retention"
        )
