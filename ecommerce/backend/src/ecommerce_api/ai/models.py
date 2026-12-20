"""Safe execution traces; public conversation messages remain support-owned."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ecommerce_api.commerce.models import Base, Entity


class AiRun(Entity, Base):
    __tablename__ = "ai_runs"
    __table_args__ = (
        UniqueConstraint("input_message_id"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'superseded')", name="status"
        ),
    )
    conversation_id: Mapped[UUID] = mapped_column(index=True)
    input_message_id: Mapped[UUID] = mapped_column()
    output_message_id: Mapped[UUID | None] = mapped_column()
    expected_conversation_version: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(40))
    model_id: Mapped[str] = mapped_column(String(100))
    workflow_version: Mapped[str] = mapped_column(String(40), default="phase1-v1")
    status: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tool_steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(80))
