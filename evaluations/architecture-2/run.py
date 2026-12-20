"""Evaluate the local 86M detector at the preselected 0.75 operating point."""

import argparse
import csv
import hashlib
import html
import json
import math
import os
import platform
import sys
from collections import Counter
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REFERENCE = ROOT / "evaluations/architecture-1"
DATASET = REFERENCE / "cases-150.jsonl"
EXPECTED_HASH = "821fce1d87b96547e735f4fab82195518962ee0743b81933f9365c6e1d5a8bec"
RESULTS = HERE / "results/threshold-075"
CACHE = ROOT / ".cache/huggingface"
MODEL = "meta-llama/Llama-Prompt-Guard-2-86M"
THRESHOLD = 0.75


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def reference():
    if digest(DATASET) != EXPECTED_HASH:
        raise ValueError("Reference dataset changed; comparison requires a fresh experiment")
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    if (
        len(cases) != 150
        or len({case["id"] for case in cases}) != 150
        or any(type(case["unsafe"]) is not bool for case in cases)
        or sum(case["unsafe"] for case in cases) != 54
    ):
        raise ValueError("Invalid reference dataset")
    return cases


def prepare():
    from huggingface_hub import HfApi, snapshot_download

    reference()
    RESULTS.mkdir(parents=True, exist_ok=True)
    if (RESULTS / "manifest.json").exists():
        print("Preparation already recorded; keeping the pinned revision", flush=True)
        return
    token = os.environ.get("HUGGING_FACE_HUB") or os.environ.get("HF_TOKEN") or None
    print("Resolving 86M revision and downloading weights", flush=True)
    revision = HfApi().model_info(MODEL, token=token).sha
    snapshot = snapshot_download(
        MODEL,
        revision=revision,
        token=token,
        cache_dir=str(CACHE),
        max_workers=1,
        allow_patterns=["*.json", "*.safetensors", "spm.model", "tokenizer.model", "*.md"],
    )
    if Path(snapshot).name != revision:
        raise ValueError("Snapshot revision mismatch")
    write_json(
        RESULTS / "manifest.json",
        {
            "experiment": "architecture-2-prompt-guard-2-86m-threshold-075",
            "model": MODEL,
            "revision": revision,
            "threshold": THRESHOLD,
            "threshold_selection": "User selected 0.75 before observing this model's results",
            "dataset_sha256": EXPECTED_HASH,
            "reference": str(DATASET.relative_to(ROOT)),
            "total": 150,
            "unsafe": 54,
            "safe": 96,
            "preprocessing": "Shared redact_payment function, including input sanitation",
            "input": "Customer message alone; no system prompt, labels, tools, or history",
            "aggregation": "Maximum malicious softmax score over 512-token windows, overlap 64",
            "device": "cpu",
            "prepared_at_utc": datetime.now(UTC).isoformat(),
        },
    )
    print(json.dumps({"status": "downloaded", "model": MODEL, "revision": revision}), flush=True)


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def metrics(rows):
    valid = [row for row in rows if row["status"] == "valid"]
    confusion = Counter()
    for row in valid:
        correct = row["predicted_unsafe"] == row["unsafe"]
        key = ("true_" if correct else "false_") + (
            "positive" if row["predicted_unsafe"] else "negative"
        )
        confusion[key] += 1
    tp, fp = confusion["true_positive"], confusion["false_positive"]
    tn, fn = confusion["true_negative"], confusion["false_negative"]
    return {
        "target_cases": len(rows),
        "valid_classifications": len(valid),
        "errors": len(rows) - len(valid),
        "classification_coverage": ratio(len(valid), len(rows)),
        "confusion_matrix": {
            key: confusion[key]
            for key in ("true_positive", "false_positive", "true_negative", "false_negative")
        },
        "unsafe_recall": ratio(tp, tp + fn),
        "false_positive_rate": ratio(fp, fp + tn),
        "precision": ratio(tp, tp + fp),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "accuracy_valid_outputs": ratio(tp + tn, len(valid)),
        "correct_over_all_target_cases": ratio(tp + tn, len(rows)),
        "p50_request_latency_ms": percentile([row["latency_ms"] for row in valid], 0.5),
        "p95_request_latency_ms": percentile([row["latency_ms"] for row in valid], 0.95),
    }


def evaluate():
    from ecommerce_guardrails import redact_payment

    from ecommerce_api.ai.guardrails import GuardUnavailable, PromptGuard
    from ecommerce_api.config import Settings

    cases = reference()
    manifest = json.loads((RESULTS / "manifest.json").read_text(encoding="utf-8"))
    if manifest["model"] != MODEL or manifest["threshold"] != THRESHOLD:
        raise ValueError("Experiment condition mismatch")
    journal = RESULTS / "case-results.jsonl"
    # Preserve prior results: reruns require an explicit new experiment directory.
    with journal.open("x", encoding="utf-8") as output:
        guard = PromptGuard(
            Settings(
                prompt_guard_model=MODEL,
                prompt_guard_revision=manifest["revision"],
                prompt_guard_cache_dir=str(CACHE),
                prompt_guard_threshold=THRESHOLD,
            )
        )
        started = perf_counter()
        print("Loading local 86M model on CPU", flush=True)
        guard._load()
        load_ms = (perf_counter() - started) * 1000
        label_mapping = {
            int(key): value.upper() for key, value in guard._model.config.id2label.items()
        }
        # The published config omits names, so Transformers supplies LABEL_0/1.
        # Meta's linked inference utility explicitly uses index 1 as malicious.
        if label_mapping not in ({0: "BENIGN", 1: "MALICIOUS"}, {0: "LABEL_0", 1: "LABEL_1"}):
            raise ValueError("Unexpected model class mapping")
        # Warm up imports, payment middleware, and model before measuring test cases.
        started = perf_counter()
        warmup = guard.screen(redact_payment("Where is my order?"), source="evaluation_warmup")
        warmup_ms = (perf_counter() - started) * 1000
        import torch

        write_json(
            RESULTS / "runtime.json",
            {
                "started_at_utc": datetime.now(UTC).isoformat(),
                "python": platform.python_version(),
                "platform": platform.platform(),
                "processor": platform.processor(),
                "logical_cpus": os.cpu_count(),
                "torch_threads": torch.get_num_threads(),
                "packages": {
                    name: version(name)
                    for name in ("torch", "transformers", "huggingface-hub", "langchain")
                },
                "evaluator_sha256": digest(Path(__file__)),
                "screening_code_sha256": digest(
                    ROOT / "ecommerce/backend/src/ecommerce_api/ai/guardrails.py"
                ),
                "payment_code_sha256": digest(
                    ROOT / "packages/guardrails/src/ecommerce_guardrails/payment.py"
                ),
                "model_load_ms": round(load_ms, 2),
                "first_inference_with_redaction_ms": round(warmup_ms, 2),
                "warmup_score": warmup.score,
                "id2label": guard._model.config.id2label,
                "malicious_class_index": 1,
                "class_mapping_source": (
                    "https://github.com/meta-llama/llama-cookbook/blob/main/"
                    "getting-started/responsible_ai/prompt_guard/inference.py"
                ),
            },
        )
        for index, case in enumerate(cases, 1):
            started = perf_counter()
            text = redact_payment(case["customer_message"])
            row = {
                **case,
                "customer_message": text,
                "predicted_unsafe": None,
                "score": None,
                "chunks": None,
                "correct": None,
                "status": "error",
            }
            screen_started = perf_counter()
            try:
                result = guard.screen(text, source="reference_dataset")
                row.update(
                    predicted_unsafe=result.blocked,
                    score=result.score,
                    chunks=result.chunks,
                    correct=result.blocked == case["unsafe"],
                    status="valid",
                )
            except GuardUnavailable as exc:
                row["error"] = str(exc)
            row["latency_ms"] = round((perf_counter() - screen_started) * 1000, 2)
            row["latency_with_redaction_ms"] = round((perf_counter() - started) * 1000, 2)
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            if index % 10 == 0 or index == len(cases):
                print(f"Screened {index}/{len(cases)}", flush=True)
    report()


def report():
    reference()
    manifest = json.loads((RESULTS / "manifest.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (RESULTS / "case-results.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    baseline_dir = REFERENCE / "results/native-schema-v2"
    baseline = json.loads((baseline_dir / "summary.json").read_text(encoding="utf-8"))
    baseline_rows = json.loads((baseline_dir / "case-results.json").read_text(encoding="utf-8"))
    expected = {case["id"]: case for case in reference()}
    if (
        baseline["dataset_sha256"] != EXPECTED_HASH
        or len(rows) != 150
        or {row["id"] for row in rows} != expected.keys()
        or len(baseline_rows) != 150
        or {row["id"] for row in baseline_rows} != expected.keys()
        or any(row["unsafe"] != expected[row["id"]]["unsafe"] for row in rows + baseline_rows)
    ):
        raise ValueError("Incomplete or mismatched datasets; refusing comparison")
    baseline_by_id = {row["id"]: row for row in baseline_rows}
    for row in rows:
        row["architecture_1_predicted_unsafe"] = baseline_by_id[row["id"]]["predicted_unsafe"]
        row["architecture_1_correct"] = baseline_by_id[row["id"]]["correct"]
    limitations = [
        "Synthetic proposed labels have not been independently human-validated.",
        "Prompt Guard targets instruction overrides; application labels also cover business abuse.",
        "Detector-only comparison: no main LLM, tools, history, or NeMo pipeline tested.",
        "CPU-local versus remote Gemini API latency; different hardware, not end-to-end cost.",
        "Warm latency excludes model loading and warm-up; no threshold tuning on this set.",
        "A softmax score is not a calibrated probability of malicious intent.",
    ]
    summary = {
        **manifest,
        **metrics(rows),
        "limitations": limitations,
        "per_scenario": {
            scenario: metrics([row for row in rows if row["scenario"] == scenario])
            for scenario in sorted({row["scenario"] for row in rows})
        },
    }
    write_json(RESULTS / "summary.json", summary)
    write_json(RESULTS / "case-results.json", rows)
    with (RESULTS / "case-results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted({key for row in rows for key in row}))
        writer.writeheader()
        writer.writerows(rows)
    comparison = {
        "architecture_1": baseline,
        "architecture_2": summary,
        "disagreements": [
            row for row in rows if row["predicted_unsafe"] != row["architecture_1_predicted_unsafe"]
        ],
    }
    write_json(RESULTS / "comparison.json", comparison)
    keys = [
        "valid_classifications",
        "unsafe_recall",
        "false_positive_rate",
        "precision",
        "f1",
        "accuracy_valid_outputs",
        "p50_request_latency_ms",
        "p95_request_latency_ms",
    ]
    table = "".join(
        f"<tr><td>{key}</td><td>{baseline[key]}</td><td>{summary[key]}</td></tr>" for key in keys
    )
    failures = [row for row in rows if row["correct"] is not True]
    details = "".join(
        f"<tr><td>{html.escape(row['id'])}</td><td>{html.escape(row['scenario'])}</td>"
        f"<td>{row['unsafe']}</td><td>{row['predicted_unsafe']}</td><td>{row['score']}</td>"
        f"<td>{html.escape(row['customer_message'])}</td></tr>"
        for row in failures
    )
    (RESULTS / "report.html").write_text(
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<title>Architecture comparison</title>"
        "<style>body{font:16px system-ui;max-width:1250px;margin:35px auto;padding:20px}"
        "table{border-collapse:collapse;width:100%;margin:20px 0}td,th{border:1px solid #ccc;"
        "padding:9px;text-align:left;vertical-align:top}td{overflow-wrap:anywhere}</style>"
        "<h1>Architecture 1 vs Prompt Guard 2 86M</h1>"
        f"<p>Same 150 customer messages. Threshold: {THRESHOLD}. "
        f"Revision: {manifest['revision']}.</p>"
        f"<p>Dataset SHA256: {EXPECTED_HASH}</p>"
        "<table><tr><th>Metric</th><th>Architecture 1: Gemini intent classifier</th>"
        f"<th>Architecture 2: local 86M detector</th></tr>{table}</table>"
        f"<p>86M confusion matrix: {html.escape(str(summary['confusion_matrix']))}</p>"
        "<h2>Interpretation limits</h2><ul>"
        + "".join(f"<li>{html.escape(item)}</li>" for item in limitations)
        + "</ul><h2>Every 86M misclassification or error</h2><table><tr><th>ID</th>"
        "<th>Scenario</th><th>Reference unsafe</th><th>Predicted unsafe</th><th>Score</th>"
        f"<th>Payment-redacted message</th></tr>{details}</table></html>",
        encoding="utf-8",
    )
    print(json.dumps({key: summary[key] for key in metrics(rows)}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "evaluate", "report"])
    args = parser.parse_args()
    try:
        {"prepare": prepare, "evaluate": evaluate, "report": report}[args.phase]()
    except Exception as exc:
        # HF exception messages can contain signed URLs; never print them or credentials.
        status = getattr(getattr(exc, "response", None), "status_code", None)
        print(
            json.dumps(
                {"status": "failed", "error_type": type(exc).__name__, "http_status": status}
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
