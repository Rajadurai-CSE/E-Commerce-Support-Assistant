"""Standalone Colab experiment; application modules and private credentials are unnecessary."""

import csv
import gc
import hashlib
import json
import math
import platform
import statistics
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def percentile(values, fraction):
    values = sorted(values)
    position = (len(values) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def run_comparison(inputs, models, output_directory, *, batch_size=8, repeats=7, require_gpu=True):
    import torch
    from huggingface_hub import snapshot_download
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    if require_gpu and not torch.cuda.is_available():
        raise RuntimeError("Select Runtime > Change runtime type > T4 GPU and rerun.")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(42)
    torch.set_num_threads(2)
    if device == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    candidate_ids = [row["chunk_id"] for row in inputs["candidates"]]
    candidate_texts = [row["content"] for row in inputs["candidates"]]
    target_id = inputs["target_chunk_id"]
    assert target_id in candidate_ids and len(set(candidate_ids)) == len(candidate_ids)
    original_query = inputs["query_variants"][0]["query"]
    original_passage = candidate_texts[candidate_ids.index(target_id)]
    environment = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "device": device,
        "gpu": torch.cuda.get_device_name(0) if device == "cuda" else None,
        "cuda": torch.version.cuda,
        "dtype": "float32",
        "torch_cpu_threads": 2,
        "batch_size": batch_size,
        "warmup_repeats": 2,
        "timing_repeats": repeats,
        "packages": {
            package: version(package)
            for package in (
                "torch",
                "transformers",
                "huggingface-hub",
                "tokenizers",
                "safetensors",
                "sentencepiece",
            )
        },
    }
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "environment": environment,
        "scope": "One intent family: nine query variants, eight passage variants, "
        "nine fixed candidates. "
        "Includes information-changing probes; not independent test cases or calibrated accuracy.",
        "input_sha256": hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
        "model_manifest": models,
        "results": [],
    }

    def synchronize():
        if device == "cuda":
            torch.cuda.synchronize()

    for specification in models:
        name = specification["name"]
        print(f"Preparing {name}: {specification['model_id']}", flush=True)
        started = time.perf_counter()
        snapshot = snapshot_download(
            specification["model_id"],
            revision=specification["revision"],
            token=False,
            cache_dir="/content/reranker-model-cache",
            max_workers=2,
            allow_patterns=["*.json", "model.safetensors", "*.model", "vocab.txt", "merges.txt"],
        )
        assert Path(snapshot).name == specification["revision"]
        download_seconds = time.perf_counter() - started
        started = time.perf_counter()
        tokenizer = AutoTokenizer.from_pretrained(
            snapshot, local_files_only=True, trust_remote_code=False
        )
        model = (
            AutoModelForSequenceClassification.from_pretrained(
                snapshot,
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
            .float()
            .to(device)
            .eval()
        )
        synchronize()
        load_seconds = time.perf_counter() - started
        assert model.config.num_labels == 1, "Review output-label mapping before testing this model"
        maximum = min(512, getattr(model.config, "max_position_embeddings", 512))
        model_memory = sum(p.numel() * p.element_size() for p in model.parameters())
        parameters = sum(p.numel() for p in model.parameters())
        print(f"Loaded {name}: {parameters / 1e6:.1f}M parameters on {device}", flush=True)

        def score(query, passages, *, tokenizer=tokenizer, model=model, maximum=maximum):
            # Reject overflow explicitly. Identical full text is used for every model.
            for passage in passages:
                if len(tokenizer(query, passage, truncation=False)["input_ids"]) > maximum:
                    raise ValueError("Input exceeds model window; no silent truncation allowed")
            scores = []
            with torch.inference_mode():
                for offset in range(0, len(passages), batch_size):
                    block = passages[offset : offset + batch_size]
                    encoded = tokenizer(
                        [query] * len(block),
                        block,
                        padding=True,
                        truncation=False,
                        return_tensors="pt",
                    ).to(device)
                    values = model(**encoded).logits.float().reshape(-1).cpu().tolist()
                    scores.extend(values)
            if len(scores) != len(passages) or not all(math.isfinite(x) for x in scores):
                raise ValueError("Invalid raw relevance scores")
            return scores

        for _ in range(2):
            score(original_query, candidate_texts)
        if device == "cuda":
            torch.cuda.reset_peak_memory_stats()
        timing_ms = []
        for _ in range(repeats):
            synchronize()
            started = time.perf_counter()
            score(original_query, candidate_texts)
            synchronize()
            timing_ms.append((time.perf_counter() - started) * 1000)

        query_results = []
        for variant in inputs["query_variants"]:
            scores = score(variant["query"], candidate_texts)
            ordering = sorted(range(len(scores)), key=lambda i: (-scores[i], candidate_ids[i]))
            target_index = candidate_ids.index(target_id)
            best_other = max(scores[i] for i in range(len(scores)) if i != target_index)
            query_results.append(
                {
                    **variant,
                    "target_rank": ordering.index(target_index) + 1,
                    "target_raw_logit": scores[target_index],
                    "best_other_logit": best_other,
                    "target_margin_over_best_other": scores[target_index] - best_other,
                    "below_zero_diagnostic_only": scores[target_index] < 0,
                    "ranked_candidates": [
                        {"chunk_id": candidate_ids[i], "raw_logit": scores[i]} for i in ordering
                    ],
                }
            )
        passage_scores = score(
            original_query, [row["passage"] for row in inputs["passage_variants"]]
        )
        baseline = passage_scores[0]
        passage_results = [
            {**row, "raw_logit": value, "delta_from_original": value - baseline}
            for row, value in zip(inputs["passage_variants"], passage_scores, strict=True)
        ]
        original = query_results[0]
        result = {
            **specification,
            "parameters": parameters,
            "parameter_memory_bytes": model_memory,
            "weight_files_bytes": sum(
                p.stat().st_size for p in Path(snapshot).glob("*.safetensors")
            ),
            "download_seconds": download_seconds,
            "load_seconds": load_seconds,
            "original_pair_tokens": len(
                tokenizer(original_query, original_passage, truncation=False)["input_ids"]
            ),
            "maximum_tokens": maximum,
            "original_target_logit": original["target_raw_logit"],
            "original_target_rank": original["target_rank"],
            "query_variants_top1": sum(row["target_rank"] == 1 for row in query_results),
            "query_variants_top3": sum(row["target_rank"] <= 3 for row in query_results),
            "query_variant_count": len(query_results),
            "query_variant_mrr": statistics.mean(1 / row["target_rank"] for row in query_results),
            "below_zero_diagnostic_count": sum(
                row["below_zero_diagnostic_only"] for row in query_results
            ),
            "nine_candidate_p50_ms": percentile(timing_ms, 0.5),
            "nine_candidate_p95_ms": percentile(timing_ms, 0.95),
            "timing_samples_ms": timing_ms,
            "peak_allocated_gpu_mib": torch.cuda.max_memory_allocated() / 2**20
            if device == "cuda"
            else None,
            "query_variants": query_results,
            "passage_variants": passage_results,
        }
        report["results"].append(result)
        # Export after each model, preserving completed work if a later download fails.
        (output_directory / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
        print(
            json.dumps(
                {
                    key: result[key]
                    for key in (
                        "name",
                        "original_target_logit",
                        "original_target_rank",
                        "query_variants_top1",
                        "query_variants_top3",
                        "nine_candidate_p50_ms",
                        "peak_allocated_gpu_mib",
                    )
                }
            ),
            flush=True,
        )
        del score, model, tokenizer
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()

    summary_keys = [
        "name",
        "parameters",
        "original_target_logit",
        "original_target_rank",
        "query_variants_top1",
        "query_variants_top3",
        "query_variant_count",
        "nine_candidate_p50_ms",
        "nine_candidate_p95_ms",
        "peak_allocated_gpu_mib",
    ]
    write_csv(
        output_directory / "summary.csv",
        [{key: row[key] for key in summary_keys} for row in report["results"]],
    )
    write_csv(
        output_directory / "query-variants.csv",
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
            for result in report["results"]
            for row in result["query_variants"]
        ],
    )
    write_csv(
        output_directory / "passage-variants.csv",
        [
            {
                "model": result["name"],
                **{
                    key: row[key]
                    for key in ("id", "intervention", "raw_logit", "delta_from_original")
                },
            }
            for result in report["results"]
            for row in result["passage_variants"]
        ],
    )
    (output_directory / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    (output_directory / "models.json").write_text(json.dumps(models, indent=2) + "\n")
    (output_directory / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
    (output_directory / "requirements-observed.txt").write_text(
        "\n".join(f"{key}=={value}" for key, value in environment["packages"].items()) + "\n"
    )
    lines = [
        "# Same-input reranker comparison",
        "",
        report["scope"],
        "",
        "All models use the same runtime hardware, float32, batch size and full input text. "
        "Timings include tokenization/validation and synchronized inference, "
        "excluding downloads/load.",
        "",
        "Raw logits and zero crossings are diagnostics, not comparable confidence or accuracy. "
        "No model is selected or deployed by this notebook.",
        "",
        "| Model | Original rank | Top-1 / 9 variants | Top-3 / 9 | p50 ms / 9 candidates |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in report["results"]:
        lines.append(
            f"| {row['name']} | {row['original_target_rank']} | "
            f"{row['query_variants_top1']} | {row['query_variants_top3']} | "
            f"{row['nine_candidate_p50_ms']:.2f} |"
        )
    (output_directory / "REPORT.md").write_text("\n".join(lines) + "\n")
    print("Comparison complete; JSON, CSV and environment reports exported.", flush=True)
    return report
