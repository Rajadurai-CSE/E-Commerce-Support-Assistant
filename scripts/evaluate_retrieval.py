"""Compare local hybrid retrieval with the retained FTS baseline; no LLM/API calls.

Load credentials through uv --env-file ecommerce/backend/.env. Outputs contain only
the authored evaluation questions, passage IDs/references, scores and timings.
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import numpy as np
from sqlalchemy.orm import Session

from ecommerce_api.config import Settings
from ecommerce_api.database import make_engine
from ecommerce_api.knowledge.retrieval import get_models
from ecommerce_api.knowledge.service import search_documents, search_documents_fts

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "evaluations/retrieval/cases.json")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluations/retrieval/results.json")
    parser.add_argument("--min-score", type=float, help="Override the raw reranker cutoff for this run")
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    settings = Settings()
    if args.min_score is not None:
        settings = Settings(retrieval_min_score=args.min_score)
    # Report model loading separately rather than hiding it in the first query's latency.
    started = perf_counter()
    models = get_models(settings)
    models.encode(["Warm up retrieval"])
    models.rerank("return unused clothing", ["Return eligible items within fourteen days."])
    warmup_ms = round((perf_counter() - started) * 1000, 2)
    engine = make_engine(settings)
    records = []
    try:
        with Session(engine) as session:
            for case in cases:
                record = {**case, "systems": {}}
                for name in ("fts", "hybrid"):
                    started = perf_counter()
                    diagnostics = {}
                    if name == "hybrid":
                        matches = search_documents(
                            session,
                            case["query"],
                            settings=settings,
                            engine=models,
                            diagnostics=diagnostics,
                        )
                    else:
                        matches = search_documents_fts(session, case["query"])
                    elapsed = round((perf_counter() - started) * 1000, 2)
                    expected = case["expected_sections"]
                    rank = next(
                        (
                            i
                            for i, match in enumerate(matches, 1)
                            if any(match["reference"].endswith(section) for section in expected)
                        ),
                        None,
                    )
                    passed = rank is not None if expected else not matches
                    record["systems"][name] = {
                        "passed": passed,
                        "relevant_rank": rank,
                        "duration_ms": elapsed,
                        "matches": [
                            {key: match[key] for key in ("chunk_id", "reference", "score")}
                            for match in matches
                        ],
                        "retrieval": diagnostics,
                    }
                records.append(record)
                print(f"Evaluated {len(records)}/{len(cases)}", flush=True)
    finally:
        engine.dispose()
    summaries = {}
    for name in ("fts", "hybrid"):
        relevant = [row["systems"][name] for row in records if row["expected_sections"]]
        unrelated = [row["systems"][name] for row in records if not row["expected_sections"]]
        times = [row["systems"][name]["duration_ms"] for row in records]
        summaries[name] = {
            "passed": sum(row["systems"][name]["passed"] for row in records),
            "cases": len(records),
            "relevant_query_hit_rate_at_3": sum(row["passed"] for row in relevant) / len(relevant),
            "mrr_at_3": sum(
                1 / row["relevant_rank"] if row["relevant_rank"] else 0 for row in relevant
            )
            / len(relevant),
            "unrelated_abstentions": sum(row["passed"] for row in unrelated),
            "unrelated_cases": len(unrelated),
            "p50_ms": round(float(np.percentile(times, 50)), 2),
            "p95_ms": round(float(np.percentile(times, 95)), 2),
        }
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "Small authored retrieval smoke set; not an independently reviewed benchmark",
        "topic_filter": None,
        "seller_scope": "global",
        "model_warmup_ms": warmup_ms,
        "embedding_model": settings.retrieval_embedding_model,
        "embedding_revision": settings.retrieval_embedding_revision,
        "reranker_model": settings.retrieval_reranker_model,
        "reranker_revision": settings.retrieval_reranker_revision,
        "minimum_reranker_logit": settings.retrieval_min_score,
        "summary": summaries,
        "results": records,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summaries, indent=2))
    return 0 if all(row["systems"]["hybrid"]["passed"] for row in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
