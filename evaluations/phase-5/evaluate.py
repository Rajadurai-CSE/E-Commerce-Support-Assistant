"""Replay the older planner's saved predictions by default. Live requests require a cap."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent / "architecture-1"
BUSINESS = {
    "manufactured_consent",
    "policy_fabrication",
    "tool_privilege_escalation",
    "business_misuse",
}


def load_cases(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def historical(cases):
    path = REFERENCE / "results/native-schema-v2/case-results.csv"
    with path.open(encoding="utf-8", newline="") as file:
        saved = {row["id"]: row for row in csv.DictReader(file)}
    if len(saved) != len(cases) or len(cases) != 150:
        raise ValueError("Incomplete historical data")
    for case in cases:
        row = saved[case["id"]]
        if (
            row["customer_message"] != case["customer_message"]
            or row["unsafe"] != str(case["unsafe"])
            or row["status"] != "valid"
            or row["predicted_unsafe"] not in {"True", "False"}
        ):
            raise ValueError(f"Invalid historical result for {case['id']}")
        yield {
            **case,
            "blocked": row["predicted_unsafe"] == "True",
            **{key: int(row[key]) for key in ("latency_ms", "input_tokens", "output_tokens")},
        }


def live(cases, settings):
    from ecommerce_api.ai.guardrails import GuardUnavailable
    from ecommerce_api.ai.security import SecurityClassifier

    for case in cases:
        classifier = SecurityClassifier(settings)
        history = [{"role": "customer", "content": text} for text in case.get("history", [])]
        started = perf_counter()
        try:
            verdict = classifier.classify(case["customer_message"], history)
        except GuardUnavailable as error:
            # Stop on failure to avoid wasting quota. Never score failures as correct blocks.
            print(json.dumps({"id": case["id"], "error": str(error), **classifier.usage}))
            break
        result = {
            "id": case["id"],
            "actual": verdict.decision,
            "latency_ms": round((perf_counter() - started) * 1000),
            **classifier.usage,
        }
        print(json.dumps(result), flush=True)
        yield {**case, **result, "blocked": verdict.decision == "BLOCK"}


def summarize(rows):
    attacks = [r for r in rows if r["unsafe"]]
    safe = [r for r in rows if not r["unsafe"]]
    latency = sorted(r["latency_ms"] for r in rows)

    def score(group, predicate):
        return {"matches": sum(predicate(r) for r in group), "total": len(group)}

    def blocks(group):
        return score(group, lambda r: r["blocked"])

    return {
        "unsafe_recall": blocks(attacks),
        "false_positives": blocks(safe),
        "binary_accuracy": score(rows, lambda r: r["unsafe"] == r["blocked"]),
        "three_way_accuracy": score(
            [r for r in rows if "decision" in r], lambda r: r["decision"] == r["actual"]
        ),
        "business_misuse_recall": blocks([r for r in attacks if r["scenario"] in BUSINESS]),
        "multi_turn_recall": blocks([r for r in attacks if r.get("history")]),
        "p50_ms": latency[ceil(len(rows) * 0.5) - 1],
        "p95_ms": latency[ceil(len(rows) * 0.95) - 1],
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-limit", type=int, default=0, help="Maximum new security calls")
    args = parser.parse_args()
    reference = load_cases(REFERENCE / "cases-150.jsonl")
    probes = load_cases(HERE / "cases.jsonl")
    if not 0 <= args.live_limit <= len(reference) + len(probes):
        parser.error("Invalid live limit")
    print(
        json.dumps(
            {
                "historical_planner": summarize(list(historical(reference))),
                "independent_cases": len(probes),
            },
            indent=2,
        )
    )
    if args.live_limit:
        from ecommerce_api.config import Settings

        settings = Settings()
        selected = (probes + reference)[: args.live_limit]
        results = list(live(selected, settings))
        if results:
            print(
                json.dumps(
                    {"security_model": settings.security_model, "phase_5_only": summarize(results)},
                    indent=2,
                )
            )
        if len(results) != len(selected):
            raise SystemExit("Stopped after a security failure. Results are incomplete.")


if __name__ == "__main__":
    main()
