"""Commerce-only Alembic environment; never introspect or alter support/public tables."""

from alembic import context
from sqlalchemy.schema import CreateSchema

import ecommerce_api.ai.models  # noqa: F401 - register commerce-owned AI run table
import ecommerce_api.knowledge.models  # noqa: F401 - register policy tables
from ecommerce_api.commerce.models import Base
from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == "commerce"
    if type_ == "table":
        # LangGraph owns its checkpoint DDL and migration history, not Alembic.
        return parent_names.get("schema_name") == "commerce" and name not in {
            "checkpoint_migrations",
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
        }
    return True


def configure(**kwargs):
    context.configure(
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        compare_type=True,
        version_table_schema="commerce",
        **kwargs,
    )


if context.is_offline_mode():
    configure(url=Settings().database_url(migration=True), literal_binds=True)
    with context.begin_transaction():
        context.execute("CREATE SCHEMA IF NOT EXISTS commerce")
        context.run_migrations()
else:
    engine = make_engine(Settings(), migration=True)
    try:
        with engine.connect() as connection:
            # Alembic must have a schema before it can create its own version table.
            connection.execute(CreateSchema("commerce", if_not_exists=True))
            connection.commit()
            configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()    
    finally:
        engine.dispose()
