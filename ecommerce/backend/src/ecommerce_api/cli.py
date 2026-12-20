"""Explicit database maintenance commands; application startup never runs migrations."""

import argparse
import json
import secrets
import sys
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from dotenv import set_key
from psycopg import sql
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ecommerce_api.ai.checkpoints import initialize_checkpoints
from ecommerce_api.ai.models import AiRun  # noqa: F401 - register the run trace model
from ecommerce_api.commerce.models import Base
from ecommerce_api.commerce.seed import seed_demo
from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine, schema_ready
from ecommerce_api.knowledge.service import seed_knowledge

BACKEND_ROOT = Path(__file__).resolve().parents[2]
APP_ROLE = "commerce_app"


def migration_config() -> Config:
    return Config(str(BACKEND_ROOT / "alembic.ini"))


def provision_runtime_role(settings: Settings, env_path: Path) -> None:
    """Persist a generated local app password without exposing it in output or arguments."""
    if not env_path.is_file():
        raise ValueError("The local environment file must exist before provisioning")
    if settings.app_db_user and settings.app_db_user != APP_ROLE:
        raise ValueError("This local provisioner only manages the commerce_app role")
    password = (
        settings.app_db_password.get_secret_value()
        if settings.app_db_password
        else secrets.token_urlsafe(32)
    )
    assert settings.db_password is not None
    with psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        connect_timeout=settings.db_connect_timeout,
        sslmode=settings.db_sslmode,
    ) as connection:
        existing = connection.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin "
            "FROM pg_roles WHERE rolname = %s",
            (APP_ROLE,),
        ).fetchone()
        if existing:
            if not settings.app_db_password or any(existing[:3]) or not existing[3]:
                raise ValueError("Existing app role is not safely configured for this project")
        else:
            connection.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}"
                ).format(sql.Identifier(APP_ROLE), sql.Literal(password))
            )
        connection.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(settings.db_name), sql.Identifier(APP_ROLE)
            )
        )
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA commerce TO {}").format(sql.Identifier(APP_ROLE))
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA commerce TO {}").format(
                sql.Identifier(APP_ROLE)
            )
        )
        connection.execute(
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA commerce GRANT SELECT ON TABLES TO {}"
            ).format(sql.Identifier(APP_ROLE))
        )
        # Writing before commit makes a failed role transaction retryable with the same local key.
        set_key(str(env_path), "ECOMMERCE_APP_DB_USER", APP_ROLE)
        set_key(str(env_path), "ECOMMERCE_APP_DB_PASSWORD", password)


def main() -> None:
    parser = argparse.ArgumentParser(description="Commerce PostgreSQL maintenance")
    parser.add_argument(
        "action", choices=("upgrade", "seed", "knowledge", "status", "check", "provision")
    )
    parser.add_argument("--local-env", type=Path, default=BACKEND_ROOT / ".env")
    args = parser.parse_args()
    try:
        settings = Settings()
        if not settings.database_configured:
            raise ValueError("Database settings are incomplete; load the local .env through uv")
        if args.action == "upgrade":
            command.upgrade(migration_config(), "head")
            print("Commerce migration is at head. No support tables were created.")
        elif args.action == "check":
            command.check(migration_config())
        elif args.action == "provision":
            provision_runtime_role(settings, args.local_env)
            print(
                "Read-only commerce_app login configured in the ignored local .env. "
                "Restart the API to load it."
            )
        else:
            engine = make_engine(settings, migration=True)
            try:
                if not schema_ready(engine):
                    raise ValueError("Commerce migrations must be applied first")
                with Session(engine) as session, session.begin():
                    if args.action == "seed":
                        counts = seed_demo(session)
                    elif args.action == "knowledge":
                        counts = seed_knowledge(session)
                    else:
                        counts = {
                            table.name: session.scalar(select(func.count()).select_from(table))
                            for table in Base.metadata.sorted_tables
                        }
                if args.action == "knowledge":
                    initialize_checkpoints(settings)
                print(json.dumps({"status": "ready", "tables": counts}, indent=2))
            finally:
                engine.dispose()
    except (SQLAlchemyError, psycopg.Error, ValidationError, OSError, ValueError) as exc:
        # Never emit a driver exception/traceback containing SQL, credentials, or connection URLs.
        print(
            f"Database command failed ({type(exc).__name__}). "
            "Check local configuration, permissions, and migration state. "
            "No credentials were displayed.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
