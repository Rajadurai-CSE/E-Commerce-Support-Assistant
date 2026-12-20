"""Restore reports from UI-recovered numbers, checking exact transfer and frozen inputs.

The Colab ZIP download bridge timed out. The generated comparison.json was opened
in Colab's file editor and copied through its browser clipboard. Repeated text is
restored from frozen inputs; all numeric scores/timing samples are checked against
per-model float64-byte checksums calculated on the original UI-read report.
"""

import hashlib
import json
import math
import statistics
import struct
from pathlib import Path

from experiment import percentile, write_csv

HERE = Path(__file__).resolve().parent


def main():
    payload = json.loads((HERE / "colab-ui-export.json").read_text(encoding="utf-8"))
    inputs = json.loads((HERE / "inputs.json").read_text(encoding="utf-8"))
    models = json.loads((HERE / "models.json").read_text(encoding="utf-8"))
    expected_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    assert payload["input_sha256"] == expected_hash, "Input snapshot changed"
    pins = {row["name"]: (row["model_id"], row["revision"]) for row in models}
    assert len(payload["results"]) == 4 and {row["name"] for row in payload["results"]} == set(pins)
    order = payload["candidate_order"]
    assert len(order) == 9 and set(order) == {row["chunk_id"] for row in inputs["candidates"]}
    target_index = order.index(inputs["target_chunk_id"])
    checks = []
    for result in payload["results"]:
        assert (result["model_id"], result["revision"]) == pins[result["name"]]
        queries = result.pop("query_logits")
        passages = result.pop("passage_logits")
        assert len(queries) == 9 and all(len(values) == 9 for values in queries)
        assert len(passages) == 8 and len(result["timing_samples_ms"]) == 7
        numbers = [number for values in queries for number in values]
        numbers += passages + result["timing_samples_ms"]
        assert all(math.isfinite(number) for number in numbers)
        checksum = 2166136261
        for number in numbers:
            for value in struct.pack("<d", number):
                checksum = ((checksum ^ value) * 16777619) & 0xFFFFFFFF
        observed = format(checksum, "x")
        assert observed == payload["transfer_checksums"][result["name"]], (
            "Numeric transfer mismatch"
        )
        checks.append(
            {
                "model": result["name"],
                "checked_numbers": len(numbers),
                "fnv1a_float64_le": observed,
                "model_pin_verified": True,
            }
        )
        result["query_variants"] = []
        for variant, scores in zip(inputs["query_variants"], queries, strict=True):
            ranking = sorted(range(9), key=lambda i: (-scores[i], order[i]))
            best_other = max(value for i, value in enumerate(scores) if i != target_index)
            result["query_variants"].append(
                {
                    **variant,
                    "target_rank": ranking.index(target_index) + 1,
                    "target_raw_logit": scores[target_index],
                    "best_other_logit": best_other,
                    "target_margin_over_best_other": scores[target_index] - best_other,
                    "below_zero_diagnostic_only": scores[target_index] < 0,
                    "ranked_candidates": [
                        {"chunk_id": order[i], "raw_logit": scores[i]} for i in ranking
                    ],
                }
            )
        rows = result["query_variants"]
        assert result["original_target_logit"] == rows[0]["target_raw_logit"]
        assert result["original_target_rank"] == rows[0]["target_rank"]
        assert result["query_variants_top1"] == sum(row["target_rank"] == 1 for row in rows)
        assert result["query_variants_top3"] == sum(row["target_rank"] <= 3 for row in rows)
        assert result["below_zero_diagnostic_count"] == sum(
            row["below_zero_diagnostic_only"] for row in rows
        )
        assert result["query_variant_mrr"] == statistics.mean(
            1 / row["target_rank"] for row in rows
        )
        assert result["nine_candidate_p50_ms"] == percentile(result["timing_samples_ms"], 0.5)
        assert result["nine_candidate_p95_ms"] == percentile(result["timing_samples_ms"], 0.95)
        result["passage_variants"] = [
            {**variant, "raw_logit": score, "delta_from_original": score - passages[0]}
            for variant, score in zip(inputs["passage_variants"], passages, strict=True)
        ]
    payload["model_manifest"] = [
        {key: row[key] for key in ("name", "model_id", "revision")} for row in models
    ]
    (HERE / "comparison.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    summary_keys = [
        "name",
        "parameters",
        "original_target_logit",
        "original_target_rank",
        "query_variants_top1",
        "query_variants_top3",
        "query_variant_count",
        "below_zero_diagnostic_count",
        "nine_candidate_p50_ms",
        "nine_candidate_p95_ms",
    ]
    write_csv(
        HERE / "summary.csv",
        [{key: row[key] for key in summary_keys} for row in payload["results"]],
    )
    write_csv(
        HERE / "query-variants.csv",
        [
            {
                "model": result["name"],
                **{
                    key: row[key]
                    for key in (
                        "id",
                        "query",
                        "intervention",
                        "target_rank",
                        "target_raw_logit",
                        "target_margin_over_best_other",
                        "below_zero_diagnostic_only",
                    )
                },
            }
            for result in payload["results"]
            for row in result["query_variants"]
        ],
    )
    write_csv(
        HERE / "passage-variants.csv",
        [
            {
                "model": result["name"],
                **{
                    key: row[key]
                    for key in ("id", "intervention", "raw_logit", "delta_from_original")
                },
            }
            for result in payload["results"]
            for row in result["passage_variants"]
        ],
    )
    (HERE / "environment.json").write_text(json.dumps(payload["environment"], indent=2) + "\n")
    verification = {
        "input_hash_verified": True,
        "models": checks,
        "rank_and_timing_summaries_recomputed": True,
        "recovery_method": payload["recovery_method"],
    }
    (HERE / "verification.json").write_text(json.dumps(verification, indent=2) + "\n")
    print(json.dumps(verification, indent=2))


if __name__ == "__main__":
    main()
