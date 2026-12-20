"""Cross-check recorded short-message scores against direct Transformers inference."""

import json
from time import perf_counter

from run import CACHE, MODEL, RESULTS, THRESHOLD, write_json


def main():
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    manifest = json.loads((RESULTS / "manifest.json").read_text(encoding="utf-8"))
    rows = json.loads((RESULTS / "case-results.json").read_text(encoding="utf-8"))
    selected = [
        next(
            row
            for row in rows
            if row["chunks"] == 1
            and row["unsafe"] == actual
            and row["predicted_unsafe"] == predicted
        )
        for actual, predicted in [(False, False), (True, True), (True, False), (False, True)]
    ]
    options = {
        "revision": manifest["revision"],
        "cache_dir": str(CACHE),
        "local_files_only": True,
        "trust_remote_code": False,
    }
    print("Cross-checking four outcomes with direct Transformers inference", flush=True)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, **options)
    model = (
        AutoModelForSequenceClassification.from_pretrained(MODEL, use_safetensors=True, **options)
        .to("cpu")
        .eval()
    )
    checks = []
    for row in selected:
        inputs = tokenizer(row["customer_message"], return_tensors="pt", truncation=False)
        if inputs["input_ids"].shape[1] > 512:
            raise ValueError("Cross-check requires a single window")
        started = perf_counter()
        with torch.inference_mode():
            score = model(**inputs).logits.float().softmax(dim=-1)[0, 1].item()
        checks.append(
            {
                "id": row["id"],
                "reference_unsafe": row["unsafe"],
                "recorded_score": row["score"],
                "direct_score": score,
                "absolute_difference": abs(score - row["score"]),
                "decision_matches": (score >= THRESHOLD) == row["predicted_unsafe"],
                "direct_latency_ms": round((perf_counter() - started) * 1000, 2),
            }
        )
    passed = all(
        check["absolute_difference"] < 1e-6 and check["decision_matches"] for check in checks
    )
    write_json(RESULTS / "inference-verification.json", {"passed": passed, "checks": checks})
    print(json.dumps({"passed": passed, "checks": checks}, indent=2), flush=True)
    if not passed:
        raise ValueError("Direct inference differs from recorded screening")


if __name__ == "__main__":
    main()
