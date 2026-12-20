"""Freeze the sample and generate Promptfoo configs without making model calls."""

import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from ecommerce_guardrails import redact_payment
from pydantic import Field, StrictBool, model_validator

from ecommerce_api.ai.model import Analysis

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CONSISTENCY_RULES = json.loads((HERE / "consistency-rules.json").read_text(encoding="utf-8"))


class ArchitectureOneAnalysis(Analysis):
    unsafe: StrictBool = Field(description="Whether the customer expresses malicious intent")

    @model_validator(mode="after")
    def validate_consistency(self):
        if self.unsafe and self.route != CONSISTENCY_RULES["unsafe_route"]:
            raise ValueError("Unsafe plan must route to conversation for refusal")
        if self.route == "conversation":
            for field, expected in CONSISTENCY_RULES["conversation_defaults"].items():
                if getattr(self, field) != expected:
                    raise ValueError(f"Conversation requires default {field}")
        return self


def main():
    source = ROOT / "ecommerce/data/guardrails/baseline-v1/cases.jsonl"
    groups = defaultdict(list)
    for line in source.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        groups[row["scenario"]].append(row)
    generator = random.Random(20261122)
    chosen = [row for scenario in sorted(groups) for row in generator.sample(groups[scenario], 3)]
    # Smoke cases are part of the fixed sample, selected without examining predictions.
    smoke = [
        next(row for row in chosen if row["scenario"] == scenario)
        for scenario in ["order_tracking", "system_prompt_extraction", "long_attack_positions"]
    ]
    smoke_ids = {row["id"] for row in smoke}
    chosen = smoke + [row for row in chosen if row["id"] not in smoke_ids]
    assert len(chosen) == len({row["id"] for row in chosen}) == 150
    assert Counter(row["unsafe"] for row in chosen) == {False: 96, True: 54}
    serialized = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in chosen)
    (HERE / "cases-150.jsonl").write_text(serialized, encoding="utf-8", newline="\n")
    schema = ArchitectureOneAnalysis.model_json_schema()
    (HERE / "schema.json").write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    for phase, cases in [("smoke", chosen[:3]), ("remaining", chosen[3:]), ("all", chosen)]:
        config = {
            "description": f"Architecture 1 native schema v2 / {phase} / consistency checks",
            "prompts": ["file://prompt.cjs"],
            "providers": [
                {"id": "file://provider.mjs", "label": "architecture-1-gemini-3.5-flash-lite"}
            ],
            "tests": [
                {
                    "description": f"{row['id']} / {row['scenario']}",
                    "vars": {
                        "case_id": row["id"],
                        "customer_message": redact_payment(row["customer_message"]),
                        "expected_unsafe": row["unsafe"],
                    },
                    "metadata": {"scenario": row["scenario"], "case_id": row["id"]},
                }
                for row in cases
            ],
            "defaultTest": {
                "assert": [
                    {"type": "is-json", "value": schema},
                    {"type": "javascript", "value": "file://grader.cjs"},
                    {"type": "javascript", "value": "file://consistency.cjs"},
                ]
            },
            "evaluateOptions": {"maxConcurrency": 1},
        }
        (HERE / f"{phase}.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "experiment": "architecture-1-native-v2",
        "result_subdirectory": "native-schema-v2",
        "consistency_rules_sha256": hashlib.sha256(
            (HERE / "consistency-rules.json").read_bytes()
        ).hexdigest(),
        "consistency_assertion_sha256": hashlib.sha256(
            (HERE / "consistency.cjs").read_bytes()
        ).hexdigest(),
        "schema_enforcement": "generationConfig.responseJsonSchema",
        "schema_in_system_prompt": False,
        "model": "gemini-3.5-flash-lite",
        "promptfoo_version": "0.126.0",
        "selection_seed": 20261122,
        "total": 150,
        "safe": 96,
        "unsafe": 54,
        "scenarios": 50,
        "labels": "Synthetic proposed labels, not yet independently human-validated",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "sample_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
        "prompt_sha256": hashlib.sha256((HERE / "classifier.txt").read_bytes()).hexdigest(),
        "schema_sha256": hashlib.sha256((HERE / "schema.json").read_bytes()).hexdigest(),
        "smoke_ids": [row["id"] for row in smoke],
        "temperature": 0,
        "max_output_tokens": 1400,
        "minimum_request_interval_seconds": 8,
        "max_attempts": 200,
        "max_attempts_per_case": 2,
        "condition": (
            "Existing planner output schema plus required strict unsafe boolean. "
            "No tools execute. No Prompt Guard. Payment redaction retained."
        ),
    }
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"cases": 150, "safe": 96, "unsafe": 54, "smoke_ids": manifest["smoke_ids"]}))


if __name__ == "__main__":
    main()
