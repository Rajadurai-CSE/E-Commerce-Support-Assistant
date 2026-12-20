"""Explicit support migration/seed commands with no credential output."""

import argparse
import json
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from support_api.config import Settings
from support_api.database import make_engine, schema_ready
from support_api.models import Agent, Base
from support_api.service import DEFAULT_AGENT_ID


def main():
    parser = argparse.ArgumentParser(description="Support-owned PostgreSQL maintenance")
    parser.add_argument("action", choices=("upgrade", "seed", "status", "check"))
    args = parser.parse_args()
    try:
        settings = Settings()
        if not settings.database_configured:
            raise ValueError("Load the local support .env through uv")
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        if args.action == "upgrade":
            command.upgrade(config, "head")
            print("Support migration is at head. Commerce tables were not changed.")
        elif args.action == "check":
            command.check(config)
        else:
            engine = make_engine(settings)
            try:
                if not schema_ready(engine):
                    raise ValueError("Apply support migrations first")
                with Session(engine) as session, session.begin():
                    if args.action == "seed":
                        session.execute(
                            insert(Agent)
                            .values(
                                id=DEFAULT_AGENT_ID,
                                display_name="Support team",
                                availability="available",
                            )
                            .on_conflict_do_nothing(index_elements=["id"])
                        )
                    counts = {
                        table.name: session.scalar(select(func.count()).select_from(table))
                        for table in Base.metadata.sorted_tables
                    }
                print(json.dumps({"status": "ready", "tables": counts}, indent=2))
            finally:
                engine.dispose()
    except (SQLAlchemyError, ValidationError, ValueError, OSError) as exc:
        print(
            f"Support command failed ({type(exc).__name__}). "
            "Check local configuration and migrations. No credentials displayed.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
