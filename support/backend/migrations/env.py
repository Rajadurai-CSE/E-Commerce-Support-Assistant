"""Alembic owns only the support schema and its version history."""

from alembic import context
from sqlalchemy.schema import CreateSchema

from support_api.config import Settings
from support_api.database import make_engine
from support_api.models import Base


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == "support"
    if type_ == "table":
        return parent_names.get("schema_name") == "support"
    return True


def configure(**kwargs):
    context.configure(
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        compare_type=True,
        version_table_schema="support",
        **kwargs,
    )


if context.is_offline_mode():
    configure(url=Settings().database_url(), literal_binds=True)
    with context.begin_transaction():
        context.execute("CREATE SCHEMA IF NOT EXISTS support")
        context.run_migrations()
else:
    engine = make_engine(Settings())
    try:
        with engine.connect() as connection:
            connection.execute(CreateSchema("support", if_not_exists=True))
            connection.commit()
            configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
