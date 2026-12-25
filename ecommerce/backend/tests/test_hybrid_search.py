"""Real PostgreSQL/FAISS scope and freshness checks with deterministic model outputs."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from ecommerce_api.ai import tools as tools_module
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.ai.workflow import policy_query
from ecommerce_api.commerce.seed import demo_id
from ecommerce_api.config import Settings
from ecommerce_api.knowledge.models import PolicyChunk
from ecommerce_api.knowledge.retrieval import RetrievalUnavailable
from ecommerce_api.knowledge.service import index_embeddings, ingest_document, search_documents


class TestModels:
    __test__ = False

    def __init__(self):
        self.inputs = []
        self.passages = []

    def encode(self, texts):
        self.inputs.append(texts)
        return [[1.0, *([0.0] * 383)] for _ in texts]

    def rerank(self, query, passages):
        self.passages = passages
        return [10.0 if "cobalt" in passage else -10.0 for passage in passages]


def settings(**changes):
    return Settings(retrieval_embedding_model="tests/scope-encoder", **changes)


def insert(session, text, **changes):
    values = dict(
        document_key=f"test:{uuid4()}",
        title="Scope policy",
        topic="general",
        source_path="tests/scope.md",
        content=f"# Scope policy\n\n## Rules\n{text}",
    )
    values.update(changes)
    return ingest_document(session, **values)


def test_hybrid_filters_before_both_rankers_and_keeps_full_query(pg_session, monkeypatch):
    pytest.importorskip("faiss")
    now = datetime.now(UTC)
    global_doc = insert(pg_session, "cobalt current global rule")
    own_seller = demo_id("seller:urban")
    own = insert(pg_session, "cobalt own seller rule", seller_id=own_seller)
    insert(pg_session, "cobalt OTHER-SELLER-SECRET", seller_id=demo_id("seller:trail"))
    insert(pg_session, "cobalt FUTURE-RULE", effective_at=now + timedelta(days=3))
    old = insert(pg_session, "cobalt RETIRED-RULE", effective_at=now - timedelta(days=2))
    insert(
        pg_session,
        "cobalt replacement rule",
        document_key=old.document_key,
        effective_at=now - timedelta(days=1),
    )
    insert(pg_session, "cobalt WRONG-TOPIC", topic="shipping")
    models, config = TestModels(), settings()
    index_embeddings(pg_session, config, engine=models)
    from ecommerce_api.knowledge import service

    original = service.lexical_ranking
    corpora = []

    def inspect(query, corpus, limit):
        corpora.extend(corpus)
        return original(query, corpus, limit)

    monkeypatch.setattr(service, "lexical_ranking", inspect)
    question = "My cobalt parcel is late; what are all my support options?"
    diagnostics = {}
    matches = search_documents(
        pg_session,
        question,
        seller_id=own_seller,
        topic="general",
        settings=config,
        engine=models,
        diagnostics=diagnostics,
    )
    assert str(own.id) in {row["document_id"] for row in matches}
    assert str(global_doc.id) in {row["document_id"] for row in matches}
    assert 0 < len(matches) <= 3
    assert models.inputs[-1] == [question]
    for marker in ["OTHER-SELLER-SECRET", "FUTURE-RULE", "RETIRED-RULE", "WRONG-TOPIC"]:
        assert not any(marker in passage for passage in [*corpora, *models.passages])
    assert diagnostics["semantic_backend"] == "faiss-flat-ip"
    # Without verified seller context, only global evidence is searchable.
    matches = search_documents(pg_session, question, settings=config, engine=models)
    assert str(own.id) not in {row["document_id"] for row in matches}


def test_index_is_idempotent_and_missing_or_stale_embeddings_fail_explicitly(pg_session):
    pytest.importorskip("faiss")
    document = insert(pg_session, "cobalt original rule")
    config, models = settings(), TestModels()
    with pytest.raises(RetrievalUnavailable, match="index_not_ready"):
        search_documents(pg_session, "cobalt", settings=config, engine=models)
    first = index_embeddings(pg_session, config, engine=models)
    assert first["embedded"] > 0
    assert index_embeddings(pg_session, config, engine=models)["embedded"] == 0
    chunk = pg_session.scalar(select(PolicyChunk).where(PolicyChunk.document_id == document.id))
    chunk.content += " New condition."
    pg_session.flush()
    with pytest.raises(RetrievalUnavailable, match="index_not_ready"):
        search_documents(pg_session, "cobalt", settings=config, engine=models)
    assert index_embeddings(pg_session, config, engine=models)["embedded"] == 1
    assert search_documents(pg_session, "cobalt", settings=config, engine=models)
    with pytest.raises(RetrievalUnavailable, match="index_not_ready"):
        search_documents(
            pg_session,
            "cobalt",
            settings=settings(retrieval_embedding_revision="new"),
            engine=models,
        )


def test_relevance_cutoff_abstains_instead_of_returning_arbitrary_neighbors(pg_session):
    pytest.importorskip("faiss")
    insert(pg_session, "axolotl rule")
    config, models = settings(), TestModels()
    index_embeddings(pg_session, config, engine=models)
    assert search_documents(pg_session, "Unrelated question", settings=config, engine=models) == []
    with pytest.raises(RetrievalUnavailable, match="query_too_large"):
        search_documents(pg_session, "word " * 500, settings=config, engine=models)


def test_document_tool_keeps_topic_optional_and_handles_unavailable_retrieval(monkeypatch):
    calls = []

    def search(*args, **kwargs):
        calls.append(kwargs)
        raise RetrievalUnavailable("retrieval_index_not_ready")

    monkeypatch.setattr(tools_module, "search_documents", search)
    for filter_topic in (False, True):
        tool = AssistantTools(
            None,
            None,
            {"mode": "ai"},
            "message",
            settings=Settings(retrieval_filter_topic=filter_topic),
        )
        result = ToolRegistry(tool).execute(
            "search_policies", {"query": "Shoes and refund options", "topic": "returns"}
        )
        assert result.error.code == "retrieval_unavailable" and not result.evidence
        assert calls[-1]["topic"] == ("returns" if filter_topic else None)
        assert tool.steps[-1]["error_code"] == "retrieval_unavailable"
        assert tool.steps[-1]["retrieval_error"] == "retrieval_index_not_ready"


def test_workflow_preserves_full_question_while_adding_followup_context():
    calls = [policy_query("And footwear, including worn shoes?", "return eligibility for footwear")]
    assert calls[0].startswith("And footwear, including worn shoes?")
    assert "return eligibility for footwear" in calls[0]


@pytest.mark.parametrize(
    "question", ["what is your shipping policy", "What's the delivery policy?"]
)
def test_broad_shipping_policy_search_includes_overview_topics(question):
    query = policy_query(question, "shipping policy")
    assert query.startswith(question)
    assert all(term in query.lower() for term in ("delivery dates", "delivery charges", "tracking"))


@pytest.mark.parametrize(
    "question",
    [
        "What is your international shipping policy?",
        "Shipping policy for damaged parcels?",
        "Where is my delivery?",
    ],
)
def test_specific_delivery_questions_keep_their_focus(question):
    assert policy_query(question, question) == question


@pytest.mark.parametrize(
    "document_query",
    ["refund policy for footwear", "What is the refund policy for FOOTWEAR?"],
)
def test_workflow_does_not_append_redundant_tool_query(document_query):
    question = "what is refund policy for footwear"
    assert policy_query(question, document_query) == question


def test_relevant_negative_logit_can_reach_answer_evidence(pg_session):
    pytest.importorskip("faiss")
    document = insert(pg_session, "cobalt footwear can be returned within fourteen days")

    class NegativeLogitModels(TestModels):
        def rerank(self, query, passages):
            return [-0.67 if "cobalt" in passage else -11.0 for passage in passages]

    config, models = settings(), NegativeLogitModels()
    index_embeddings(pg_session, config, engine=models)
    matches = search_documents(
        pg_session, "refund policy for footwear", settings=config, engine=models
    )
    assert [row["document_id"] for row in matches] == [str(document.id)]
    # An explicit stricter deployment cutoff still takes precedence.
    assert (
        search_documents(
            pg_session,
            "refund policy for footwear",
            settings=config.model_copy(update={"retrieval_min_score": 0.0}),
            engine=models,
        )
        == []
    )
