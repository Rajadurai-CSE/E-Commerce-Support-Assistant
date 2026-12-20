"""Verify a Colab report ZIP against frozen inputs before importing its small reports."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    inputs = json.loads((HERE / "inputs.json").read_text(encoding="utf-8"))
    models = json.loads((HERE / "models.json").read_text(encoding="utf-8"))
    pins = {row["name"]: (row["model_id"], row["revision"]) for row in models}
    with ZipFile(args.archive) as archive:
        info = archive.getinfo("comparison.json")
        if info.file_size > 5_000_000:
            raise ValueError("Unexpectedly large comparison report")
        report = json.loads(archive.read(info))
        expected_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        if report["input_sha256"] != expected_hash:
            raise ValueError("Frozen-input hash mismatch")
        if {row["name"] for row in report["results"]} != set(pins):
            raise ValueError("Expected one completed result for all four pinned models")
        if len(report["results"]) != len(pins):
            raise ValueError("Duplicate model results")
        candidate_ids = {row["chunk_id"] for row in inputs["candidates"]}
        target = inputs["target_chunk_id"]
        for result in report["results"]:
            if (result["model_id"], result["revision"]) != pins[result["name"]]:
                raise ValueError("Unexpected model revision")
            expected_queries = inputs["query_variants"]
            if len(result["query_variants"]) != len(expected_queries):
                raise ValueError("Missing query variants")
            for expected, row in zip(expected_queries, result["query_variants"], strict=True):
                if any(row[key] != expected[key] for key in ("id", "query", "intervention")):
                    raise ValueError("Changed query probe")
                ranked = row["ranked_candidates"]
                if (
                    len(ranked) != len(candidate_ids)
                    or {r["chunk_id"] for r in ranked} != candidate_ids
                ):
                    raise ValueError("Changed candidate set")
                scores = [r["raw_logit"] for r in ranked]
                if not all(math.isfinite(value) for value in scores) or scores != sorted(
                    scores, reverse=True
                ):
                    raise ValueError("Invalid relevance scores or ranking")
                rank = next(i for i, r in enumerate(ranked, 1) if r["chunk_id"] == target)
                if (
                    rank != row["target_rank"]
                    or ranked[rank - 1]["raw_logit"] != row["target_raw_logit"]
                ):
                    raise ValueError("Target score/rank mismatch")
            for key, cutoff in (("query_variants_top1", 1), ("query_variants_top3", 3)):
                if result[key] != sum(
                    row["target_rank"] <= cutoff for row in result["query_variants"]
                ):
                    raise ValueError("Summary rank count mismatch")
            if len(result["passage_variants"]) != len(inputs["passage_variants"]):
                raise ValueError("Missing passage probes")
            for expected, row in zip(
                inputs["passage_variants"], result["passage_variants"], strict=True
            ):
                if any(row[key] != expected[key] for key in ("id", "passage", "intervention")):
                    raise ValueError("Changed passage probe")
                if not math.isfinite(row["raw_logit"]):
                    raise ValueError("Invalid passage score")
        # Read only explicitly named, size-bounded reports; no untrusted path extraction.
        for filename in (
            "comparison.json",
            "summary.csv",
            "query-variants.csv",
            "passage-variants.csv",
            "environment.json",
            "requirements-observed.txt",
            "REPORT.md",
        ):
            info = archive.getinfo(filename)
            if info.file_size > 5_000_000:
                raise ValueError("Unexpectedly large exported file")
            (HERE / filename).write_bytes(archive.read(info))
    print(
        json.dumps(
            {
                "verified_models": len(report["results"]),
                "query_variants_per_model": 9,
                "passage_variants_per_model": 8,
                "candidate_set_per_query": 9,
                "device": report["environment"]["device"],
                "gpu": report["environment"]["gpu"],
            }
        )
    )


if __name__ == "__main__":
    main()
