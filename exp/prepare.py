"""Read-only policy snapshot and deterministic candidate pooling in the app environment."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine
from ecommerce_api.knowledge.chunking import CHUNKING_VERSION, chunk_document
from ecommerce_api.knowledge.models import PolicyChunk, PolicyDocument
from ecommerce_api.knowledge.retrieval import (
    get_models,
    lexical_ranking,
    passage_text,
    reciprocal_rank_fusion,
    semantic_ranking,
)
from ecommerce_api.knowledge.service import POLICY_DIRECTORY, POLICY_SOURCES

from run_paths import ROOT, run_directory

HERE = run_directory()
OUT = HERE / "data"
DATA = OUT


def read(name):
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def write(name, data):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def snapshot():
    if (OUT / "snapshot.json").exists():
        print("Using existing frozen snapshot; no database changes.", flush=True)
        return
    load_dotenv(ROOT / "ecommerce/backend/.env")
    settings = Settings()
    engine = make_engine(settings)
    sources = {f"policies/{filename}" for filename, _ in POLICY_SOURCES}
    now = datetime.now(UTC)
    records = []
    try:
        with Session(engine) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            documents = list(session.scalars(select(PolicyDocument).where(
                PolicyDocument.source_path.in_(sources),
                PolicyDocument.seller_id.is_(None),
                PolicyDocument.effective_from <= now,
                or_(PolicyDocument.effective_to.is_(None), PolicyDocument.effective_to > now),
            ).order_by(PolicyDocument.document_key)))
            if {doc.source_path for doc in documents} != sources or len(documents) != len(sources):
                raise ValueError("Expected exactly the five active global policy documents")
            for document in documents:
                local = (POLICY_DIRECTORY / Path(document.source_path).name).read_text(encoding="utf-8").strip()
                if document.content != local or document.content_hash != digest(local):
                    raise ValueError("Indexed policies differ from files; explicit re-indexing required")
                rows = list(session.scalars(select(PolicyChunk).where(
                    PolicyChunk.document_id == document.id
                ).order_by(PolicyChunk.chunk_index)))
                parsed = chunk_document(local)
                if [row.content for row in rows] != [chunk.content for chunk in parsed]:
                    raise ValueError("Indexed chunks differ from the current chunker")
                for row in rows:
                    records.append({
                        "chunk_id": str(row.id), "document_id": str(document.id),
                        "document_version": document.version,
                        "document_hash": document.content_hash,
                        "source_path": document.source_path,
                        "section_index": row.section_index, "chunk_index": row.chunk_index,
                        "heading": " / ".join(row.heading_path),
                        "content": row.content, "content_hash": digest(row.content),
                    })
    finally:
        engine.dispose()
    for i, record in enumerate(records, 1):
        record["alias"] = f"C{i:03d}"
    corpus_digest = digest(json.dumps(records, sort_keys=True, ensure_ascii=False))
    settings_profile = {
        "model": settings.retrieval_embedding_model,
        "revision": settings.retrieval_embedding_revision,
    }
    vectors = get_models(settings).encode([passage_text(row["content"]) for row in records])
    write("snapshot.json", {
        "snapshot_id": "policy-" + corpus_digest[:12],
        "created_at": now.isoformat(), "corpus_sha256": corpus_digest,
        "chunking_version": CHUNKING_VERSION, "embedding": settings_profile,
        "chunks": records,
    })
    write("embeddings.json", {"snapshot_id": "policy-" + corpus_digest[:12], "vectors": vectors})
    print(f"Frozen {len(documents)} documents / {len(records)} chunks.", flush=True)


def pool():
    snapshot, generated, embeddings = [read(name) for name in [
        "snapshot.json", "questions.json", "embeddings.json"
    ]]
    if len({item["snapshot_id"] for item in [snapshot, generated, embeddings]}) != 1:
        raise ValueError("Snapshot mismatch")
    chunks = snapshot["chunks"]
    index_by_id = {chunk["chunk_id"]: i for i, chunk in enumerate(chunks)}
    corpus = tuple(passage_text(chunk["content"]) for chunk in chunks)
    settings = Settings(
        retrieval_embedding_model=snapshot["embedding"]["model"],
        retrieval_embedding_revision=snapshot["embedding"]["revision"],
    )
    models = get_models(settings)
    vectors = models.encode([passage_text(q["question"]) for q in generated["questions"]])
    neighborhoods = {}
    for anchor, chunk in enumerate(chunks):
        siblings = [i for i, other in enumerate(chunks)
                    if i != anchor and other["document_id"] == chunk["document_id"]]
        similar = sorted(siblings, key=lambda i: (
            -float(np.dot(embeddings["vectors"][anchor], embeddings["vectors"][i])), i
        ))[:2]
        adjacent = [i for i in siblings if abs(chunks[i]["section_index"] - chunk["section_index"]) == 1]
        neighborhoods[anchor] = (similar, adjacent)
    pools = []
    for question, vector in zip(generated["questions"], vectors, strict=True):
        anchor = index_by_id[question["source_chunk_id"]]
        similar, adjacent = neighborhoods[anchor]
        sparse = lexical_ranking(question["question"], corpus, 5)
        dense = semantic_ranking(vector, embeddings["vectors"], 5)
        fused = reciprocal_rank_fusion([sparse, dense], 5)
        methods = {"source": [anchor], "bm25_top5": sparse, "dense_top5": dense,
                   "rrf_top5": fused, "adjacent_section": adjacent, "similar_siblings": similar}
        membership = {}
        for method, indices in methods.items():
            for index in indices:
                membership.setdefault(index, []).append(method)
        selected = sorted(membership)
        pools.append({
            "question_id": question["question_id"],
            "candidate_ids": [chunks[i]["chunk_id"] for i in selected],
            "origins": {chunks[i]["chunk_id"]: membership[i] for i in selected},
            "retrieval_runs": {key: [chunks[i]["chunk_id"] for i in indices] for key, indices in methods.items()},
            "unjudged_chunk_count": len(chunks) - len(selected),
        })
    write("pools.json", {"snapshot_id": snapshot["snapshot_id"], "question_set_sha256": generated["question_set_sha256"],
                        "top_k_per_method": 5, "reranking": False, "pools": pools})
    print(f"Pooled {sum(len(row['candidate_ids']) for row in pools)} pairs for {len(pools)} questions.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["snapshot", "pool"])
    parser.add_argument("--run", default="all-policies")
    args = parser.parse_args()
    HERE = run_directory(args.run)
    DATA = OUT = HERE / "data"
    if args.action == "pool" and (DATA / "pools.json").exists():
        print("Using the frozen candidate pools; create a new run to change inputs.")
        raise SystemExit(0)
    try:
        {"snapshot": snapshot, "pool": pool}[args.action]()
    except Exception as exc:
        print(f"Policy preparation failed: {type(exc).__name__}. No database writes were made.", flush=True)
        raise SystemExit(1) from None
