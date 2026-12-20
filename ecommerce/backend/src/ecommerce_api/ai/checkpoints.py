"""Persistent workflow state in commerce-owned PostgreSQL checkpoint tables."""

from contextlib import contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

from ecommerce_api.config import Settings


@contextmanager
def checkpoint_store(settings: Settings, *, migration: bool = False):
    url = settings.database_url(migration=migration)
    with psycopg.connect(
        host=url.host,
        port=url.port,
        dbname=url.database,
        user=url.username,
        password=url.password,
        sslmode=settings.db_sslmode,
        connect_timeout=settings.db_connect_timeout,
        options="-c timezone=UTC -c search_path=commerce",
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
    ) as connection:
        yield PostgresSaver(connection)


def initialize_checkpoints(settings: Settings) -> None:
    """Explicit setup command only; never run DDL on ordinary application startup."""
    with checkpoint_store(settings, migration=True) as store:
        store.setup()
