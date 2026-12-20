"""Knowledge tables share commerce ownership while retaining immutable source versions."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, REAL, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from ecommerce_api.commerce.models import Base, Entity


class PolicyDocument(Entity, Base):
    __tablename__ = "policy_documents"
    __table_args__ = (
        UniqueConstraint("document_key", "version"),
        CheckConstraint("version > 0", name="version"),
        CheckConstraint(
            "topic IN ('shipping', 'refunds', 'returns', 'seller', 'general')", name="topic"
        ),
        CheckConstraint("length(trim(content)) > 0", name="content"),
        CheckConstraint("content_hash ~ '^[a-f0-9]{64}$'", name="content_hash"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from", name="effective_interval"
        ),
        Index(
            "uq_policy_current_version",
            "document_key",
            unique=True,
            postgresql_where=text("effective_to IS NULL"),
        ),
    )
    document_key: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(String(200))
    topic: Mapped[str] = mapped_column(String(24), index=True)
    seller_id: Mapped[UUID | None] = mapped_column(ForeignKey("commerce.sellers.id"))
    source_path: Mapped[str] = mapped_column(String(250))
    version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content: Mapped[str] = mapped_column(Text)


class PolicyChunk(Entity, Base):
    __tablename__ = "policy_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),
        CheckConstraint("chunk_index >= 0", name="chunk_index"),
        CheckConstraint("length(trim(content)) > 0", name="content"),
        Index("ix_policy_chunks_search", "search_vector", postgresql_using="gin"),
    )
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("commerce.policy_documents.id"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    section_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    subchunk_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    heading_path: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english'::regconfig, content)", persisted=True)
    )


class PolicyChunkEmbedding(Entity, Base):
    __tablename__ = "policy_chunk_embeddings"
    __table_args__ = (
        UniqueConstraint("chunk_id", "model", "revision", "preprocessing_version"),
        CheckConstraint("input_hash ~ '^[a-f0-9]{64}$'", name="input_hash"),
        CheckConstraint(
            "array_ndims(embedding) = 1 AND cardinality(embedding) = 384", name="dimensions"
        ),
    )
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey("commerce.policy_chunks.id"), index=True)
    model: Mapped[str] = mapped_column(String(160))
    revision: Mapped[str] = mapped_column(String(64))
    preprocessing_version: Mapped[str] = mapped_column(String(64))
    input_hash: Mapped[str] = mapped_column(String(64))
    # Durable vectors use ordinary PostgreSQL arrays; FAISS handles similarity search.
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL))
