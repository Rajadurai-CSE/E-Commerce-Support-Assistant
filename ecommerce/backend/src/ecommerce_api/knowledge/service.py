"""Versioned ingestion and scoped BM25 + FAISS retrieval with cross-encoder reranking."""

import hashlib
import logging
import math
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from ecommerce_api.config import Settings
from ecommerce_api.knowledge.chunking import MAX_CHUNK_CHARS, chunk_document
from ecommerce_api.knowledge.models import PolicyChunk, PolicyChunkEmbedding, PolicyDocument
from ecommerce_api.knowledge.retrieval import (
    PREPROCESSING_VERSION,
    RetrievalEngine,
    RetrievalUnavailable,
    get_models,
    input_hash,
    lexical_ranking,
    passage_text,
    reciprocal_rank_fusion,
    semantic_ranking,
    terms,
    validate_vectors,
)

logger = logging.getLogger(__name__)

POLICY_DIRECTORY = Path(__file__).resolve().parents[4] / "data" / "policies"
POLICY_SOURCES = (
    ("shipping.md", "shipping"),
    ("receiving.md", "shipping"),
    ("refunds.md", "refunds"),
    ("returns.md", "returns"),
    ("sellers.md", "seller"),
    ("payments.md", "general"),
)
TOPICS = {"shipping", "refunds", "returns", "seller", "general"}
# PostgreSQL removes English stop words. These additional generic request terms should
# not make an unrelated passage match just because its title contains the word policy.
GENERIC_QUERY_TERMS = {
    "policy",
    "policies",
    "please",
    "tell",
    "explain",
    "information",
    "details",
    "question",
    "know",
    "understand",
    "product",
    "products",
    "store",
}


def split_sections(content: str) -> list[str]:
    """Compatibility interface; every returned passage includes its inherited headings."""
    return [chunk.content for chunk in chunk_document(content)]


def ingest_document(
    session: Session,
    *,
    document_key: str,
    title: str,
    topic: str,
    source_path: str,
    content: str,
    seller_id: UUID | None = None,
    effective_at: datetime | None = None,
) -> PolicyDocument:
    """Append a source version, preserving old chunks and citation IDs. Caller commits."""
    content = content.strip()
    if not content or topic not in TOPICS or not title.strip() or not document_key.strip():
        raise ValueError("A policy source needs a key, title, valid topic, and nonempty content")
    chunks = chunk_document(content)  # Validate all blocks before retiring an existing version.
    if not chunks:
        raise ValueError("A policy source needs a nonempty content section")
    effective_at = effective_at or datetime.now(UTC)
    if effective_at.tzinfo is None:
        raise ValueError("Policy effective times must include a timezone")
    lock_key = int.from_bytes(
        hashlib.sha256(document_key.encode()).digest()[:8], "big", signed=True
    )
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
    current = session.scalar(
        select(PolicyDocument)
        .where(PolicyDocument.document_key == document_key, PolicyDocument.effective_to.is_(None))
        .with_for_update()
    )
    # Find document with no effective end date

    digest = hashlib.sha256(content.encode()).hexdigest()

    if current is not None:
        if current.seller_id != seller_id:
            raise ValueError("A document key cannot change seller scope")
        if (
            current.content_hash == digest
            and current.title == title
            and current.topic == topic
            and current.source_path == source_path
        ):
            existing = list(
                session.scalars(
                    select(PolicyChunk)
                    .where(PolicyChunk.document_id == current.id)
                    .order_by(PolicyChunk.chunk_index)
                )
            )

            if [row.content for row in existing] == [chunk.content for chunk in chunks]:
                # Backfill lineage on legacy small chunks while preserving citation IDs.
                for row, chunk in zip(existing, chunks, strict=True):
                    row.section_index = chunk.section_index
                    row.subchunk_index = chunk.subchunk_index
                    row.heading_path = list(chunk.heading_path)
                return current
        if effective_at <= current.effective_from:
            raise ValueError("A new policy version must begin after its previous version")
        version = current.version + 1
        current.effective_to = effective_at
        session.flush()
    else:
        version = 1
    document_id = uuid5(NAMESPACE_URL, f"ecommerce-rag-ai:policy:{document_key}:{version}")
    document = PolicyDocument(
        id=document_id,
        document_key=document_key,
        title=title,
        topic=topic,
        seller_id=seller_id,
        source_path=source_path,
        version=version,
        content_hash=digest,
        effective_from=effective_at,
        effective_to=None,
        content=content,
    )
    session.add(document)
    session.flush()
    for index, chunk in enumerate(chunks):
        session.add(
            PolicyChunk(
                id=uuid5(document_id, str(index)),
                document_id=document.id,
                chunk_index=index,
                content=chunk.content,
                section_index=chunk.section_index,
                subchunk_index=chunk.subchunk_index,
                heading_path=list(chunk.heading_path),
            )
        )
    session.flush()
    return document


def seed_knowledge(session: Session) -> dict[str, int]:
    """Ingest local authored sources idempotently, never resetting source history."""
    # Support workflow rules belong to the application, not customer policy evidence.
    for legacy in session.scalars(
        select(PolicyDocument).where(
            PolicyDocument.document_key == "global:support",
            PolicyDocument.effective_to.is_(None),
        )
    ):
        legacy.effective_to = max(
            datetime.now(UTC), legacy.effective_from + timedelta(microseconds=1)
        )
    session.flush()

    for filename, topic in POLICY_SOURCES:
        content = (POLICY_DIRECTORY / filename).read_text(encoding="utf-8")
        first_line = content.splitlines()[0]
        title = first_line.removeprefix("# ").strip()
        ingest_document(
            session,
            document_key=f"global:{Path(filename).stem}",
            title=title,
            topic=topic,
            source_path=f"policies/{filename}",
            content=content,
        )
    return {
        "policy_documents": session.scalar(select(func.count()).select_from(PolicyDocument)) or 0,
        "policy_chunks": session.scalar(select(func.count()).select_from(PolicyChunk)) or 0,
    }


def search_documents_fts(
    session: Session,
    query: str,
    *,
    topic: str | None = None,
    seller_id: UUID | None = None,
    limit: int = 3,
) -> list[dict]:
    """Return current applicable evidence; score is raw FTS rank, not model confidence."""
    terms = [
        word.lower()
        for word in re.findall(r"[A-Za-z0-9]+", query[:2000])
        if word.lower() not in GENERIC_QUERY_TERMS
    ]
    if not terms or (topic is not None and topic not in TOPICS):
        return []
    search_query = func.websearch_to_tsquery("english", " OR ".join(terms))
    rank = func.ts_rank_cd(PolicyChunk.search_vector, search_query).label("score")
    now = datetime.now(UTC)
    scope = PolicyDocument.seller_id.is_(None)
    if seller_id is not None:
        scope = or_(scope, PolicyDocument.seller_id == seller_id)
    statement = (
        select(PolicyDocument, PolicyChunk, rank)
        .join(PolicyChunk, PolicyChunk.document_id == PolicyDocument.id)
        .where(
            PolicyDocument.effective_from <= now,
            or_(PolicyDocument.effective_to.is_(None), PolicyDocument.effective_to > now),
            scope,
            func.length(PolicyChunk.content) <= MAX_CHUNK_CHARS,
            PolicyChunk.search_vector.op("@@")(search_query),
        )
    )
    if topic is not None:
        statement = statement.where(PolicyDocument.topic == topic)
    rows = session.execute(
        statement.order_by(rank.desc(), PolicyDocument.document_key, PolicyChunk.chunk_index).limit(
            max(1, min(limit, 10))
        )
    )
    result = []
    for document, chunk, score in rows:
        section = next(
            (line[3:] for line in chunk.content.splitlines() if line.startswith("## ")),
            document.title,
        )
        result.append(
            {
                "document_id": str(document.id),
                "chunk_id": str(chunk.id),
                "title": document.title,
                "content": chunk.content,
                "reference": f"{document.source_path} — {section}",
                "score": float(score),
            }
        )
    return result


def _profile(settings: Settings):
    return (
        PolicyChunkEmbedding.model == settings.retrieval_embedding_model,
        PolicyChunkEmbedding.revision == settings.retrieval_embedding_revision,
        PolicyChunkEmbedding.preprocessing_version == PREPROCESSING_VERSION,
    )


def index_embeddings(
    session: Session, settings: Settings, *, engine: RetrievalEngine | None = None
):
    """Explicit, idempotent backfill; runtime search never mutates or downloads an index."""
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 703881421})
    # Retired sources remain citable but need no new embeddings. Future versions
    # are prepared now so activation at their effective date needs no runtime write.
    now = datetime.now(UTC)
    chunks = list(
        session.scalars(
            select(PolicyChunk)
            .join(PolicyDocument, PolicyChunk.document_id == PolicyDocument.id)
            .where(or_(PolicyDocument.effective_to.is_(None), PolicyDocument.effective_to > now))
            .order_by(PolicyChunk.id)
        )
    )
    existing = {
        row.chunk_id: row
        for row in session.scalars(select(PolicyChunkEmbedding).where(*_profile(settings)))
    }
    pending = []
    for chunk in chunks:
        if max(len(chunk.content), len(passage_text(chunk.content))) > MAX_CHUNK_CHARS:
            raise ValueError(
                "Legacy chunk exceeds 2000 characters; re-ingest as a new version first"
            )
        if chunk.id not in existing or existing[chunk.id].input_hash != input_hash(chunk.content):
            pending.append(chunk)
    if pending:
        vectors = validate_vectors(
            (engine or get_models(settings)).encode([passage_text(row.content) for row in pending]),
            len(pending),
        )
        for chunk, vector in zip(pending, vectors, strict=True):
            row = existing.get(chunk.id)
            if row is None:
                row = PolicyChunkEmbedding(
                    id=uuid5(
                        chunk.id,
                        f"{settings.retrieval_embedding_model}:{settings.retrieval_embedding_revision}:"
                        f"{PREPROCESSING_VERSION}",
                    ),
                    chunk_id=chunk.id,
                    model=settings.retrieval_embedding_model,
                    revision=settings.retrieval_embedding_revision,
                    preprocessing_version=PREPROCESSING_VERSION,
                )
                session.add(row)
            row.input_hash = input_hash(chunk.content)
            row.embedding = vector
        session.flush()
    return {"chunks": len(chunks), "embedded": len(pending), "reused": len(chunks) - len(pending)}


def search_documents(
    session: Session,
    query: str,
    *,
    topic: str | None = None,
    seller_id: UUID | None = None,
    limit: int = 3,
    settings: Settings | None = None,
    engine: RetrievalEngine | None = None,
    diagnostics: dict | None = None,
) -> list[dict]:
    settings = settings or Settings()
    query = passage_text(query)
    if not terms(query) or (topic is not None and topic not in TOPICS) or limit <= 0:
        return []
    if len(query) > 2000:
        raise RetrievalUnavailable("retrieval_query_too_large")
    if settings.retrieval_mode == "fts":
        return search_documents_fts(
            session, query, topic=topic, seller_id=seller_id, limit=min(limit, 3)
        )
    now = datetime.now(UTC)
    scope = PolicyDocument.seller_id.is_(None)
    if seller_id is not None:
        scope = or_(scope, PolicyDocument.seller_id == seller_id)
    statement = (
        select(PolicyDocument, PolicyChunk)
        .join(PolicyChunk, PolicyChunk.document_id == PolicyDocument.id)
        .where(
            PolicyDocument.effective_from <= now,
            or_(PolicyDocument.effective_to.is_(None), PolicyDocument.effective_to > now),
            scope,
        )
    )
    if topic is not None:
        statement = statement.where(PolicyDocument.topic == topic)
    # Filtering precedes both retrievers; scoped BM25 statistics never include another seller.
    rows = list(
        session.execute(
            statement.order_by(PolicyDocument.document_key, PolicyChunk.chunk_index).limit(10001)
        )
    )
    if not rows:
        return []
    if len(rows) > 10000:
        raise RetrievalUnavailable("retrieval_corpus_too_large")
    if any(len(chunk.content) > MAX_CHUNK_CHARS for _, chunk in rows):
        raise RetrievalUnavailable("retrieval_oversized_chunk")
    ids = [chunk.id for _, chunk in rows]
    indexed = {
        row.chunk_id: row
        for row in session.scalars(
            select(PolicyChunkEmbedding).where(
                PolicyChunkEmbedding.chunk_id.in_(ids), *_profile(settings)
            )
        )
    }
    if any(
        chunk.id not in indexed or indexed[chunk.id].input_hash != input_hash(chunk.content)
        for _, chunk in rows
    ):
        raise RetrievalUnavailable("retrieval_index_not_ready")
    models = engine or get_models(settings)
    corpus = tuple(passage_text(chunk.content) for _, chunk in rows)
    if any(len(content) > MAX_CHUNK_CHARS for content in corpus):
        raise RetrievalUnavailable("retrieval_oversized_chunk")
    lexical = lexical_ranking(query, corpus, settings.retrieval_candidates)
    vector = validate_vectors(models.encode([query]), 1)[0]
    semantic = semantic_ranking(
        vector, [indexed[key].embedding for key in ids], settings.retrieval_candidates
    )
    fused = reciprocal_rank_fusion([lexical, semantic], settings.retrieval_rerank_candidates)
    scores = models.rerank(query, [corpus[index] for index in fused])
    if len(scores) != len(fused) or any(not math.isfinite(score) for score in scores):
        raise RetrievalUnavailable("retrieval_invalid_reranker_scores")
    ranked = sorted(zip(fused, scores, strict=True), key=lambda pair: (-pair[1], pair[0]))
    result = []
    for index, score in ranked:
        if score < settings.retrieval_min_score:
            continue
        document, chunk = rows[index]
        heading = (
            " / ".join(chunk.heading_path[1:] or chunk.heading_path)
            if chunk.heading_path
            else next(
                (line[3:] for line in chunk.content.splitlines() if line.startswith("## ")),
                document.title,
            )
        )
        result.append(
            {
                "document_id": str(document.id),
                "chunk_id": str(chunk.id),
                "title": document.title,
                "content": corpus[index],
                "reference": f"{document.source_path} — {heading}",
                "score": float(score),
            }
        )
        if len(result) >= min(limit, 3):
            break
    details = {
        "mode": "hybrid",
        "semantic_backend": "faiss-flat-ip",
        "eligible": len(rows),
        "bm25_candidates": len(lexical),
        "semantic_candidates": len(semantic),
        "reranked": len(fused),
        "returned": len(result),
        "embedding_model": settings.retrieval_embedding_model,
        "embedding_revision": settings.retrieval_embedding_revision,
        "reranker_model": settings.retrieval_reranker_model,
        "reranker_revision": settings.retrieval_reranker_revision,
        "minimum_reranker_logit": settings.retrieval_min_score,
    }
    if diagnostics is not None:
        diagnostics.update(details)
        diagnostics["ranked_candidates"] = [
            {
                "chunk_id": str(rows[index][1].id),
                "score": float(score),
                "reference": rows[index][0].source_path,
            }
            for index, score in ranked
        ]
    logger.info("retrieval.completed", extra={"fields": details})
    return result
