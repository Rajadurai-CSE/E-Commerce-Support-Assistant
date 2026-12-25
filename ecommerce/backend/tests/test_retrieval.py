"""Chunk integrity, retrieval fusion and explicit failure boundaries; no network required."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from ecommerce_api.config import Settings
from ecommerce_api.knowledge.chunking import MAX_CHUNK_CHARS, chunk_document
from ecommerce_api.knowledge.retrieval import (
    LocalModels,
    RetrievalUnavailable,
    lexical_ranking,
    reciprocal_rank_fusion,
    semantic_ranking,
    validate_vectors,
)
from ecommerce_api.knowledge.service import POLICY_SOURCES


def test_model_cache_is_shared_across_launch_directories(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.delenv("ECOMMERCE_RETRIEVAL_CACHE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert Path(Settings().retrieval_cache_dir) == root / ".cache" / "huggingface"
    monkeypatch.setenv("ECOMMERCE_RETRIEVAL_CACHE_DIR", ".cache/huggingface")
    monkeypatch.chdir(root / "ecommerce" / "backend")
    assert Path(Settings().retrieval_cache_dir) == root / ".cache" / "huggingface"
    assert Settings(retrieval_cache_dir=str(tmp_path)).retrieval_cache_dir == str(tmp_path)


def test_existing_policy_chunks_keep_exact_text_and_order():
    root = Path(__file__).resolve().parents[2] / "data/policies"
    total = 0
    for path in root.glob("*.md"):
        content = path.read_text(encoding="utf-8")
        lines = content.strip().splitlines()
        title = lines[0]
        sections = re.split(r"(?m)(?=^## )", "\n".join(lines[1:]))
        old = [f"{title}\n\n{section.strip()}".strip() for section in sections if section.strip()]
        new = chunk_document(content)
        assert [chunk.content for chunk in new] == old
        assert all(len(chunk.content) <= MAX_CHUNK_CHARS for chunk in new)
        total += len(new)
    assert {path.name for path in root.glob("*.md")} == {name for name, _ in POLICY_SOURCES}
    assert total >= 30


def test_long_section_retains_every_paragraph_and_heading_lineage():
    paragraphs = [f"Paragraph {i}: " + "Evidence. " * 60 for i in range(8)]
    chunks = chunk_document(
        "# Policy\n\n## Footwear\n\n### Eligibility\n\n" + "\n\n".join(paragraphs)
    )
    assert len(chunks) > 1
    assert all(chunk.heading_path == ("Policy", "Footwear", "Eligibility") for chunk in chunks)
    assert [chunk.subchunk_index for chunk in chunks] == list(range(len(chunks)))
    assert all(chunk.section_index == 0 for chunk in chunks)
    assert all(len(chunk.content) <= MAX_CHUNK_CHARS for chunk in chunks)
    assert all(
        sum(paragraph.strip() in chunk.content for chunk in chunks) == 1 for paragraph in paragraphs
    )


def test_long_tables_repeat_headers_and_qualifiers_without_losing_rows():
    rows = [f"| ITEM-{i:03} | {'Conditions ' * 8} |" for i in range(65)]
    content = (
        "# Policy\n\n## Eligibility\n\nAll rows require original packaging.\n\n"
        "| Item | Conditions |\n| --- | --- |\n"
        + "\n".join(rows)
        + "\n\nNote: all rows exclude used items."
    )
    chunks = chunk_document(content)
    table_chunks = [chunk for chunk in chunks if "| Item | Conditions |" in chunk.content]
    assert len(table_chunks) > 1
    assert all("| --- | --- |" in chunk.content for chunk in table_chunks)
    assert all(
        "original packaging" in chunk.content and "exclude used" in chunk.content
        for chunk in table_chunks
    )
    assert all(sum(row in chunk.content for chunk in table_chunks) == 1 for row in rows)
    assert all(len(chunk.content) <= MAX_CHUNK_CHARS for chunk in chunks)


def test_fenced_headings_do_not_create_fake_sections():
    chunks = chunk_document("# Policy\n\n## Rules\n\n```text\n## Not a section\n```\n\nFinal rule.")
    assert len(chunks) == 1
    assert chunks[0].heading_path == ("Policy", "Rules")


@pytest.mark.parametrize(
    "body", ["x" * 2001, "| Item | Rule |\n| --- | --- |\n| a | " + "x" * 2001 + " |"]
)
def test_indivisible_oversized_units_fail_instead_of_truncating(body):
    with pytest.raises(ValueError, match="2000"):
        chunk_document("# Policy\n\n## Rules\n\n" + body)


def test_fusion_deduplicates_and_rewards_agreement():
    assert reciprocal_rank_fusion([[0, 1, 1], [1, 2]], 3) == [1, 0, 2]


def test_bm25_handles_single_document_negative_idf_and_no_matches():
    assert lexical_ranking("axolotl", ("axolotl guidance",), 8) == [0]
    assert lexical_ranking("xylophone", ("shoe returns",), 8) == []
    assert lexical_ranking("policy", ("policy",), 8) == []


@pytest.mark.parametrize("vectors", [None, [], [[1.0, 2.0]], [[0.0] * 384], [[float("nan")] * 384]])
def test_invalid_embeddings_are_rejected(vectors):
    with pytest.raises(RetrievalUnavailable, match="invalid_embeddings"):
        validate_vectors(vectors, 1)


def test_vectors_are_normalized_before_storage_and_query():
    result = validate_vectors([[2.0, *([0.0] * 383)]], 1)
    assert result[0][0] == 1 and sum(value * value for value in result[0]) == 1


def test_faiss_exact_cosine_search_matches_expected_neighbors_and_index_refresh():
    pytest.importorskip("faiss")
    north = [1.0, *([0.0] * 383)]
    south = [-1.0, *([0.0] * 383)]
    east = [0.0, 1.0, *([0.0] * 382)]
    assert semantic_ranking(north, [south, east, north], 3) == [2, 1, 0]
    # A changed eligible subset must not retain neighbors from the previous index.
    assert semantic_ranking(north, [south, east], 8) == [1, 0]


def test_local_model_rejects_token_overflow_before_encoding():
    models = LocalModels(Settings())
    models._encoder = SimpleNamespace(
        tokenizer=lambda *_a, **_kw: {"input_ids": list(range(513))}, max_seq_length=512
    )
    with pytest.raises(RetrievalUnavailable, match="input_too_large"):
        models.encode(["Oversized"])


def test_reranker_rejects_pair_overflow_instead_of_silently_truncating():
    models = LocalModels(Settings())
    models._encoder = object()
    models._reranker = SimpleNamespace(
        max_length=512, tokenizer=lambda *_a, **_kw: {"input_ids": list(range(513))}
    )
    with pytest.raises(RetrievalUnavailable, match="input_too_large"):
        models.rerank("Question", ["Oversized passage"])
