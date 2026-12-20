"""Explicit retrieval model preparation, vector backfill, and live search checks."""

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine, schema_ready
from ecommerce_api.knowledge.retrieval import RetrievalUnavailable, get_models
from ecommerce_api.knowledge.service import index_embeddings, search_documents, seed_knowledge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "index", "search", "status"])
    parser.add_argument("--query", default="How long can I return unused shoes?")
    parser.add_argument("--topic", choices=["shipping", "returns", "refunds", "seller", "general"])
    args = parser.parse_args()
    settings = Settings()
    try:
        if args.action == "prepare":
            from huggingface_hub import snapshot_download

            token = os.environ.get("HUGGING_FACE_HUB") or os.environ.get("HF_TOKEN") or None
            for model, revision in (
                (settings.retrieval_embedding_model, settings.retrieval_embedding_revision),
                (settings.retrieval_reranker_model, settings.retrieval_reranker_revision),
            ):
                print(f"Preparing {model}", flush=True)
                snapshot = snapshot_download(
                    model,
                    revision=revision,
                    token=token,
                    cache_dir=settings.retrieval_cache_dir,
                    max_workers=1,
                    allow_patterns=["*.json", "model.safetensors", "vocab.txt", "*.md"],
                )
                if Path(snapshot).name != revision:
                    raise ValueError("Unexpected model revision")
            models = get_models(settings)
            models.encode(["Where is my order?"])
            models.rerank(
                "return unused shoes", ["Unused shoes can be returned within fourteen days."]
            )
            print(json.dumps({"status": "ready", "device": "cpu"}))
            return 0
        engine = make_engine(settings, migration=args.action == "index")
        try:
            if args.action == "status":
                with engine.connect():
                    print(
                        json.dumps(
                            {
                                "semantic_backend": "faiss-flat-ip",
                                "schema_ready": schema_ready(engine),
                            }
                        )
                    )
                return 0
            if not schema_ready(engine):
                raise ValueError("Apply commerce migrations before indexing or searching")
            with Session(engine) as session, session.begin():
                if args.action == "index":
                    seed_knowledge(session)  # Hydrate lineage, preserving existing small-chunk IDs.
                    result = index_embeddings(session, settings)
                else:
                    diagnostics = {}
                    matches = search_documents(
                        session,
                        args.query,
                        topic=args.topic,
                        settings=settings,
                        diagnostics=diagnostics,
                    )
                    result = {"matches": matches, "retrieval": diagnostics}
                print(json.dumps(result, indent=2, ensure_ascii=False))
        finally:
            engine.dispose()
    except Exception as exc:
        # Driver and Hub exceptions may include credentials/URLs. Emit only safe categories.
        code = str(exc) if isinstance(exc, RetrievalUnavailable) else type(exc).__name__
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_code": code,
                    "hint": "Check retrieval dependencies, cached models, migrations "
                    "and explicit embedding backfill.",
                }
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
