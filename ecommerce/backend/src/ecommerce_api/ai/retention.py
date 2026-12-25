"""Delete a retired chat's memory, with Support retaining IDs until acknowledgement."""

import logging
from uuid import UUID

import anyio
from sqlalchemy import Engine, delete, text
from sqlalchemy.orm import Session

from ecommerce_api.ai.checkpoints import checkpoint_store
from ecommerce_api.ai.models import AiRun
from ecommerce_api.config import Settings
from ecommerce_api.support_client import SupportClient

logger = logging.getLogger(__name__)
CLEANUP_PATH = "/api/v1/internal/general-chat-cleanup"


def lock_turn(session: Session, identifier: UUID) -> bool:
    """Serialize deletion and agent turns for this conversation only."""
    return session.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"ai-turn:{identifier}"},
    )


def cleanup_memory(
    session: Session, settings: Settings, support: SupportClient, identifiers: list[UUID]
) -> None:
    """Clear all checkpoint versions and traces before acknowledging any IDs."""
    if not identifiers:
        return
    try:
        completed = [key for key in identifiers if lock_turn(session, key)]
        if not completed:
            return
        with checkpoint_store(settings) as store:
            for identifier in completed:
                store.delete_thread(str(identifier))
        session.execute(delete(AiRun).where(AiRun.conversation_id.in_(completed)))
        session.commit()
        support.request(
            "POST", CLEANUP_PATH + "/complete", {"completed": list(map(str, completed))}
        )
        logger.info("chat.memory_deleted", extra={"fields": {"count": len(completed)}})
    except Exception as exc:
        # A partial deletion or a lost acknowledgement is safe to retry.
        session.rollback()
        logger.warning("chat.cleanup_pending", extra={"fields": {"error_type": type(exc).__name__}})


def sweep(engine: Engine, settings: Settings, support: SupportClient) -> None:
    """Only Support can mark threads eligible for scheduled removal."""
    pending = support.request("POST", CLEANUP_PATH)
    with Session(engine) as session:
        cleanup_memory(session, settings, support, [UUID(key) for key in pending])


async def run_cleanup(engine: Engine, settings: Settings, support: SupportClient) -> None:
    while True:
        await anyio.sleep(settings.general_chat_cleanup_interval_seconds)
        try:
            await anyio.to_thread.run_sync(sweep, engine, settings, support)
        except Exception as exc:
            logger.warning(
                "chat.cleanup_failed", extra={"fields": {"error_type": type(exc).__name__}}
            )
