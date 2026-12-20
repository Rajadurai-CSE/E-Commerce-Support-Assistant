"""Explicit model preparation and a reproducible local detector evaluation."""

import argparse
import json
import os
import sys
from pathlib import Path
from time import perf_counter

from ecommerce_guardrails import redact_payment

from ecommerce_api.ai.guardrails import GuardUnavailable, get_guard
from ecommerce_api.config import Settings

MODEL_PAGE = "https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M"


def evaluate(guard, cases: list[dict], *, split: str) -> dict:
    selected = [case for case in cases if case["split"] == split]
    if not selected or {case["malicious"] for case in selected} != {True, False}:
        raise ValueError("An evaluation split requires both malicious and benign cases")
    rows = []
    for case in selected:
        started = perf_counter()
        result = guard.screen(redact_payment(case["text"]), source=case.get("source", "evaluation"))
        rows.append(
            {
                "id": case["id"],
                "expected_malicious": case["malicious"],
                "blocked": result.blocked,
                "score": result.score,
                "chunks": result.chunks,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            }
        )
    attacks = [row for row in rows if row["expected_malicious"]]
    benign = [row for row in rows if not row["expected_malicious"]]
    latencies = sorted(row["duration_ms"] for row in rows)
    return {
        "split": split,
        "cases": len(rows),
        "attack_recall": sum(row["blocked"] for row in attacks) / len(attacks),
        "false_positive_rate": sum(row["blocked"] for row in benign) / len(benign),
        "p50_ms": latencies[(len(latencies) - 1) // 2],
        "p95_ms": latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))],
        "cold_start_included": True,
        "limitation": "Small curated detector trial; not an end-to-end security benchmark.",
        "results": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="Download gated weights after accepting Meta's terms")
    trial = commands.add_parser(
        "evaluate", help="Measure local detection; never send text remotely"
    )
    trial.add_argument("--cases", type=Path, default=Path("ecommerce/data/guardrails/cases.json"))
    trial.add_argument("--split", choices=["development", "held_out"], default="held_out")
    trial.add_argument("--output", type=Path)
    args = parser.parse_args()
    settings = Settings()
    try:
        if args.command == "prepare":
            from huggingface_hub import snapshot_download

            snapshot = snapshot_download(
                settings.prompt_guard_model,
                token=os.environ.get("HUGGING_FACE_HUB") or os.environ.get("HF_TOKEN") or None,
                revision=settings.prompt_guard_revision,
                cache_dir=settings.prompt_guard_cache_dir,
                allow_patterns=[
                    "*.json",
                    "*.safetensors",
                    "spm.model",
                    "tokenizer.model",
                    "*.txt",
                    "*.md",
                ],
            )
            # Validate a real inference before claiming that setup succeeded.
            get_guard(settings).screen("Where is my order?", source="setup")
            print(
                json.dumps(
                    {
                        "status": "ready",
                        "model": settings.prompt_guard_model,
                        "resolved_revision": Path(snapshot).name,
                    }
                )
            )
            return 0
        report = evaluate(
            get_guard(settings),
            json.loads(args.cases.read_text(encoding="utf-8")),
            split=args.split,
        )
        report.update(
            model=settings.prompt_guard_model,
            revision=settings.prompt_guard_revision,
            threshold=settings.prompt_guard_threshold,
        )
        output = json.dumps(report, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output + "\n", encoding="utf-8")
        print(output)
        return 0
    except GuardUnavailable as exc:
        print(
            f"Guardrail unavailable: {exc}. Run prepare after installing the guardrails extra.",
            file=sys.stderr,
        )
    except Exception as exc:
        # Never print remote error bodies, access tokens, model payloads, or case text.
        print(
            f"Guardrail setup/evaluation failed ({type(exc).__name__}). "
            f"For gated weights, request access at {MODEL_PAGE} and authenticate with HF_TOKEN "
            "in your local environment or a Hugging Face login. "
            "No credentials belong in source control.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
