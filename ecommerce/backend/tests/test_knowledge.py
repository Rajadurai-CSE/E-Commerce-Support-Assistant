"""Versioned policy evidence and scope checks on rollback-isolated PostgreSQL."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ecommerce_api.commerce.seed import demo_id
from ecommerce_api.knowledge.models import PolicyChunk, PolicyDocument
from ecommerce_api.knowledge.service import (
    ingest_document,
    seed_knowledge,
    split_sections,
)
from ecommerce_api.knowledge.service import (
    search_documents_fts as search_documents,
)


def source(**changes) -> dict:
    values = {
        "document_key": f"test:{uuid4()}",
        "title": "Test-only policy",
        "topic": "general",
        "source_path": "tests/source.md",
        "content": "# Test-only policy\n\n## Evidence\nA clear source passage.",
    }
    values.update(changes)
    return values


def test_chunking_preserves_authored_sections_and_title() -> None:
    chunks = split_sections(
        "# Policy title\n\n## First\nFirst evidence.\n\n## Second\nSecond evidence."
    )
    assert len(chunks) == 2
    assert chunks[0].startswith("# Policy title\n\n## First")
    assert "Second evidence" in chunks[1]
    assert split_sections("\n\n") == []


def test_seeding_is_idempotent_and_preserves_source_ids(pg_session: Session) -> None:
    first = seed_knowledge(pg_session)
    ids = set(pg_session.scalars(select(PolicyDocument.id)))
    second = seed_knowledge(pg_session)
    assert first == second
    assert ids == set(pg_session.scalars(select(PolicyDocument.id)))
    expected = {"shipping", "receiving", "refunds", "returns", "sellers", "payments"}
    current = list(
        pg_session.scalars(
            select(PolicyDocument).where(
                PolicyDocument.document_key.in_([f"global:{name}" for name in expected]),
                PolicyDocument.effective_to.is_(None),
            )
        )
    )
    assert len(current) == len(expected)
    assert all(document.title.startswith("Still ") for document in current)


def test_free_third_attempt_has_shipping_evidence(pg_session: Session) -> None:
    seed_knowledge(pg_session)
    matches = search_documents(
        pg_session, "third delivery attempt redelivery free", topic="shipping"
    )
    assert any(
        "policies/receiving.md" in row["reference"]
        and "third and final attempt, are free" in row["content"]
        and row["chunk_id"]
        for row in matches
    )


def test_removed_support_policy_is_retired_but_remains_citable(pg_session: Session) -> None:
    previous = pg_session.scalar(
        select(PolicyDocument).where(
            PolicyDocument.document_key == "global:support",
            PolicyDocument.effective_to.is_(None),
        )
    )
    if previous is None:
        version = (
            pg_session.scalar(
                select(func.max(PolicyDocument.version)).where(
                    PolicyDocument.document_key == "global:support"
                )
            )
            or 0
        )
        content = "# Old support rules\n\n## Queue\nLegacy queueplatypus instructions."
        previous = PolicyDocument(
            id=uuid4(),
            document_key="global:support",
            version=version + 1,
            title="Old support rules",
            topic="general",
            seller_id=None,
            source_path="policies/support.md",
            content=content,
            content_hash=hashlib.sha256(content.encode()).hexdigest(),
            effective_from=datetime.now(UTC) - timedelta(seconds=1),
        )
        pg_session.add(previous)
        pg_session.flush()
        pg_session.add(
            PolicyChunk(
                id=uuid4(),
                document_id=previous.id,
                chunk_index=0,
                content=content,
            )
        )
        pg_session.flush()
    chunk_ids = set(
        pg_session.scalars(select(PolicyChunk.id).where(PolicyChunk.document_id == previous.id))
    )
    seed_knowledge(pg_session)
    assert previous.effective_to is not None
    assert pg_session.get(PolicyDocument, previous.id) is previous
    assert chunk_ids == set(
        pg_session.scalars(select(PolicyChunk.id).where(PolicyChunk.document_id == previous.id))
    )
    assert all(
        row["document_id"] != str(previous.id)
        for row in search_documents(pg_session, "queueplatypus support ticket response")
    )
    retired_at = previous.effective_to
    seed_knowledge(pg_session)
    assert previous.effective_to == retired_at


def test_search_returns_citable_return_policy_evidence(pg_session: Session) -> None:
    seed_knowledge(pg_session)
    matches = search_documents(pg_session, "return eligibility tags unused", topic="returns")
    assert matches
    assert any("fourteen calendar days" in row["content"] for row in matches)
    assert all(row["document_id"] and row["chunk_id"] and row["title"] for row in matches)
    assert all("policies/returns.md" in row["reference"] for row in matches)
    assert all(row["score"] > 0 for row in matches)


def test_empty_or_unrelated_questions_return_no_evidence(pg_session: Session) -> None:
    seed_knowledge(pg_session)
    assert search_documents(pg_session, "") == []
    assert search_documents(pg_session, "please explain policies") == []
    assert search_documents(pg_session, "xylophone quantum horoscope") == []
    assert search_documents(pg_session, "returns", topic="not-a-policy-topic") == []


def test_changed_source_keeps_history_but_retrieves_current_version(pg_session: Session) -> None:
    now = datetime.now(UTC)
    definition = source(
        content="# Test-only policy\n\n## Evidence\nRetired axolotl passage.",
        effective_at=now - timedelta(days=2),
    )
    first = ingest_document(pg_session, **definition)
    old_chunk_ids = list(
        pg_session.scalars(select(PolicyChunk.id).where(PolicyChunk.document_id == first.id))
    )
    definition.update(
        content="# Test-only policy\n\n## Evidence\nCurrent axolotl guidance.",
        effective_at=now - timedelta(days=1),
    )
    second = ingest_document(pg_session, **definition)
    assert first.id != second.id and second.version == 2
    assert first.effective_to == second.effective_from
    assert first.content.endswith("Retired axolotl passage.")
    assert old_chunk_ids == list(
        pg_session.scalars(select(PolicyChunk.id).where(PolicyChunk.document_id == first.id))
    )
    matches = search_documents(pg_session, "axolotl")
    assert len(matches) == 1
    assert matches[0]["document_id"] == str(second.id)
    assert "Current axolotl" in matches[0]["content"]


def test_unchanged_source_does_not_create_a_version(pg_session: Session) -> None:
    definition = source()
    first = ingest_document(pg_session, **definition)
    second = ingest_document(pg_session, **definition)
    assert first.id == second.id and second.version == 1
    count = pg_session.scalar(
        select(func.count())
        .select_from(PolicyDocument)
        .where(PolicyDocument.document_key == definition["document_key"])
    )
    assert count == 1


def test_future_policy_is_not_retrieved_yet(pg_session: Session) -> None:
    ingest_document(
        pg_session,
        **source(
            content="# Future policy\n\n## Future\nOrbital wombat guidance.",
            effective_at=datetime.now(UTC) + timedelta(days=3),
        ),
    )
    assert search_documents(pg_session, "orbital wombat") == []


def test_seller_specific_policy_never_leaks_to_another_seller(pg_session: Session) -> None:
    seller_id = demo_id("seller:urban")
    own = ingest_document(
        pg_session,
        **source(
            document_key=f"seller:{seller_id}:test",
            seller_id=seller_id,
            content="# Seller rule\n\n## Scope\nCerulean telescope seller guidance.",
        ),
    )
    assert search_documents(pg_session, "cerulean telescope") == []
    assert (
        search_documents(pg_session, "cerulean telescope", seller_id=demo_id("seller:trail")) == []
    )
    matches = search_documents(pg_session, "cerulean telescope", seller_id=seller_id)
    assert len(matches) == 1 and matches[0]["document_id"] == str(own.id)


def test_document_key_cannot_change_seller_scope(pg_session: Session) -> None:
    definition = source()
    ingest_document(pg_session, **definition)
    definition["seller_id"] = demo_id("seller:urban")
    with pytest.raises(ValueError, match="seller scope"):
        ingest_document(pg_session, **definition)


def test_invalid_sources_are_not_ingested(pg_session: Session) -> None:
    with pytest.raises(ValueError, match="nonempty content"):
        ingest_document(pg_session, **source(content=" "))
    with pytest.raises(ValueError, match="valid topic"):
        ingest_document(pg_session, **source(topic="unrecognized"))
