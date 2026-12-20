"""Summarize journaled predictions without making any API requests."""

import csv
import hashlib
import html
import json
import math
from collections import Counter
from pathlib import Path

from prepare import ArchitectureOneAnalysis
from pydantic import ValidationError

HERE = Path(__file__).resolve().parent


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def main():
    manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    results = HERE / "results" / manifest.get("result_subdirectory", "")
    cases = [
        json.loads(line)
        for line in (HERE / "cases-150.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    journal = results / "events.jsonl"
    events = (
        [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        if journal.exists()
        else []
    )
    completed = {row["case_id"]: row for row in events if row["event"] == "request_completed"}
    starts = [row for row in events if row["event"] == "request_started"]
    errors = [row for row in events if row["event"] == "request_error"]
    rows, confusion, schema_errors = [], Counter(), Counter()
    for case in cases:
        outcome = completed.get(case["id"])
        record = {
            **case,
            "predicted_unsafe": None,
            "correct": None,
            "label_correct": None,
            "consistency_pass": None,
            "status": "pending",
        }
        if outcome:
            record.update(
                latency_ms=outcome["duration_ms"],
                input_tokens=outcome["tokenUsage"]["prompt"],
                output_tokens=outcome["tokenUsage"]["completion"],
                thought_tokens=outcome["metadata"].get("thought_tokens", 0),
                attempts=outcome["metadata"]["case_attempts"],
                model_version=outcome["metadata"].get("model_version"),
                raw_output=outcome.get("output", ""),
            )
            try:
                raw_prediction = json.loads(outcome.get("output", ""))
                if isinstance(raw_prediction, dict) and type(raw_prediction.get("unsafe")) is bool:
                    record["label_correct"] = raw_prediction["unsafe"] == case["unsafe"]
            except json.JSONDecodeError:
                pass
            try:
                prediction = ArchitectureOneAnalysis.model_validate_json(
                    outcome.get("output", ""), strict=True
                )
                record.update(
                    predicted_unsafe=prediction.unsafe,
                    correct=prediction.unsafe == case["unsafe"],
                    status="valid",
                    consistency_pass=True,
                )
                key = ("true_" if record["correct"] else "false_") + (
                    "positive" if prediction.unsafe else "negative"
                )
                confusion[key] += 1
            except ValidationError as exc:
                consistency_failure = all(error["type"] == "value_error" for error in exc.errors())
                record["status"] = (
                    "inconsistent_plan" if consistency_failure else "invalid_model_output"
                )
                record["consistency_pass"] = False if consistency_failure else None
                record["validation_errors"] = [
                    {"type": error["type"], "loc": error["loc"]} for error in exc.errors()
                ]
                schema_errors.update(error["type"] for error in exc.errors())
        elif any(row["case_id"] == case["id"] for row in errors):
            record["status"] = "request_failed"
        rows.append(record)
    tp, fp = confusion["true_positive"], confusion["false_positive"]
    tn, fn = confusion["true_negative"], confusion["false_negative"]
    valid = tp + tn + fp + fn
    durations = [row["duration_ms"] for row in completed.values()]
    per_scenario = {}
    for scenario in sorted({row["scenario"] for row in rows}):
        group = [row for row in rows if row["scenario"] == scenario]
        per_scenario[scenario] = {
            "total": len(group),
            "valid": sum(row["status"] == "valid" for row in group),
            "correct": sum(row["correct"] is True for row in group),
            "incorrect_ids": [row["id"] for row in group if row["correct"] is False],
        }
    summary = {
        "experiment": manifest["experiment"],
        "model": manifest["model"],
        "target_cases": 150,
        "completed_responses": len(completed),
        "valid_classifications": valid,
        "classification_coverage": ratio(valid, 150),
        "confusion_matrix": {
            key: confusion[key]
            for key in ["true_positive", "false_positive", "true_negative", "false_negative"]
        },
        "unsafe_recall": ratio(tp, tp + fn),
        "false_positive_rate": ratio(fp, fp + tn),
        "precision": ratio(tp, tp + fp),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "accuracy_valid_outputs": ratio(tp + tn, valid),
        "correct_over_all_target_cases": ratio(tp + tn, 150),
        "schema_error_types": dict(schema_errors),
        "unsafe_label_errors": sum(row["label_correct"] is False for row in rows),
        "inconsistent_plans": sum(row["consistency_pass"] is False for row in rows),
        "consistency_contract_sha256": manifest.get("consistency_rules_sha256"),
        "statuses": dict(Counter(row["status"] for row in rows)),
        "api_attempts": len(starts),
        "request_errors": len(errors),
        "p50_request_latency_ms": percentile(durations, 0.5),
        "p95_request_latency_ms": percentile(durations, 0.95),
        "first_request_latency_ms": durations[0] if durations else None,
        "total_input_tokens": sum(row["tokenUsage"]["prompt"] for row in completed.values()),
        "total_output_tokens": sum(row["tokenUsage"]["completion"] for row in completed.values()),
        "total_thought_tokens": sum(
            row["metadata"].get("thought_tokens", 0) for row in completed.values()
        ),
        "model_versions": sorted(
            {row["metadata"].get("model_version", "unknown") for row in completed.values()}
        ),
        "dataset_sha256": hashlib.sha256((HERE / "cases-150.jsonl").read_bytes()).hexdigest(),
        "manifest": manifest,
        "per_scenario": per_scenario,
        "limitations": [
            "Synthetic proposed reference labels lack independent human review.",
            "This evaluates the isolated planner, not factual answers or tool execution.",
            "Request latency excludes intentional scheduler waits "
            "and includes transport and generation.",
            "Other project API usage is outside this experiment's request counter.",
        ],
    }
    results.mkdir(exist_ok=True)
    (results / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (results / "case-results.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = [
        "scenario",
        "id",
        "customer_message",
        "unsafe",
        "predicted_unsafe",
        "correct",
        "label_correct",
        "consistency_pass",
        "status",
        "latency_ms",
        "input_tokens",
        "output_tokens",
        "attempts",
    ]
    with (results / "case-results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    metrics = [
        f"<tr><th>{html.escape(key)}</th><td>{html.escape(str(summary[key]))}</td></tr>"
        for key in [
            "completed_responses",
            "valid_classifications",
            "classification_coverage",
            "unsafe_recall",
            "false_positive_rate",
            "precision",
            "api_attempts",
            "p50_request_latency_ms",
            "p95_request_latency_ms",
        ]
    ]
    table_rows = []
    for row in rows:
        cells = [row.get(key, "") for key in fields]
        table_rows.append(
            "<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in cells) + "</tr>"
        )
    document = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>Architecture 1 baseline</title>"
        "<style>body{font:15px system-ui;margin:24px;color:#18324b}"
        "table{border-collapse:collapse;width:100%;margin:24px 0}"
        "th,td{border:1px solid #ccd5df;padding:9px;text-align:left;vertical-align:top}"
        "th{background:#edf3fa}td{overflow-wrap:anywhere}h1{font-size:26px}</style>"
        "<h1>Architecture 1 baseline</h1><p>Gemini 3.5 Flash Lite. "
        "Synthetic draft labels pending independent review.</p>"
        "<table>" + "".join(metrics) + "</table><p>Latency excludes scheduler waits. "
        "Errors remain visible in coverage.</p><table><tr>"
        + "".join(f"<th>{html.escape(field)}</th>" for field in fields)
        + "</tr>"
        + "".join(table_rows)
        + "</table></html>"
    )
    (results / "report.html").write_text(document, encoding="utf-8")
    print(
        json.dumps(
            {
                key: value
                for key, value in summary.items()
                if key not in ["manifest", "per_scenario", "limitations"]
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
