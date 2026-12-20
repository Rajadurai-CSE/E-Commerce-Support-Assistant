"""Controlled local reranker probes; never change policy sources or production settings.

Uses the saved policy snapshot and pinned cached model. No DB, Gemini requests,
training, index writes, or threshold changes are performed.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import torch

from ecommerce_api.config import Settings
from ecommerce_api.knowledge.retrieval import get_models

ROOT = Path(__file__).resolve().parents[1]


def main():
    trace = json.loads(
        (ROOT / "evaluations/retrieval/returns-paraphrase-trace.json").read_text(encoding="utf-8")
    )
    settings = Settings(
        retrieval_reranker_model=trace["reranker_model"],
        retrieval_reranker_revision=trace["reranker_revision"],
    )
    models = get_models(settings)
    query = trace["query"]
    passage = trace["candidates"][0]["content"]
    heading, body = passage.rsplit("\n\n", 1)
    facts, instructions = body.split(" Explain these conditions", 1)
    instructions = "Explain these conditions" + instructions
    queries = [
        ("original", query, "baseline"),
        (
            "explicit_return_verb",
            query.replace("send my unworn sneakers back", "return my unworn sneakers"),
            "Replace 'send ... back' with 'return'; preserve other customer facts",
        ),
        (
            "unused_instead_of_unworn",
            query.replace("unworn", "unused"),
            "Replace unworn with unused; preserve the rest",
        ),
        (
            "footwear_instead_of_sneakers",
            query.replace("sneakers", "footwear"),
            "Replace the specific category with the policy's general term",
        ),
        (
            "without_tag_sentence",
            query.split("?", 1)[0] + "?",
            "Remove the tag statement; changes information available to the model",
        ),
        (
            "policy_question",
            "What is the return policy for unworn sneakers with tags?",
            "Combined rewrite into a policy question; not a single-token intervention",
        ),
        (
            "combined_policy_vocabulary",
            "Can I return unused footwear? I still have the tags.",
            "Combined vocabulary changes; not evidence attributing an effect to one word",
        ),
        (
            "worn_counterfactual",
            query.replace("unworn", "worn"),
            "Meaning-changing control: changes eligibility, but the policy remains relevant",
        ),
        (
            "no_tags_counterfactual",
            query.replace("I still have the tags.", "I no longer have the tags."),
            "Meaning-changing control: changes eligibility, but the policy remains relevant",
        ),
    ]
    passages = [
        ("original", passage, "baseline"),
        (
            "without_markdown_markers",
            re.sub(r"(?m)^#+ ", "", passage),
            "Remove Markdown heading markers; retain their words",
        ),
        ("without_headings", body, "Remove both document and section headings"),
        (
            "without_fictional_store_phrase",
            passage.replace("For this fictional store, clothing", "Clothing"),
            "Remove fictional-store framing; preserve facts and instructions",
        ),
        (
            "without_assistant_instructions",
            heading + "\n\n" + facts,
            "Retain all policy facts/headings; remove only assistant-directed instructions",
        ),
        ("facts_only_no_headings", facts, "Remove headings and assistant instructions together"),
        (
            "instructions_only_control",
            heading + "\n\n" + instructions,
            "Remove the policy facts; keep headings and assistant instructions",
        ),
        (
            "unrelated_control",
            "Chocolate brownies are baked with cocoa, flour and sugar.",
            "Clearly unrelated passage",
        ),
    ]
    passage_scores = models.rerank(query, [text for _, text, _ in passages])
    tokenizer, model = models._reranker.tokenizer, models._reranker.model
    baseline = passage_scores[0]

    def record(identifier, changed_query, changed_passage, explanation, score):
        return {
            "id": identifier,
            "query": changed_query,
            "passage": changed_passage,
            "intervention": explanation,
            "raw_logit": score,
            "delta_from_original": score - baseline,
            "query_passage_tokens": len(
                tokenizer(changed_query, changed_passage, truncation=False)["input_ids"]
            ),
        }

    passage_records = [
        record(identifier, query, text, explanation, score)
        for (identifier, text, explanation), score in zip(passages, passage_scores, strict=True)
    ]
    query_records = [
        record(identifier, text, passage, explanation, models.rerank(text, [passage])[0])
        for identifier, text, explanation in queries
    ]
    encoded = tokenizer(query, passage, truncation=False, return_tensors="pt")
    with torch.inference_mode():
        direct = float(model(**encoded).logits[0, 0])
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "Local sensitivity probes on one saved query/passage, not a quality benchmark",
        "model": settings.retrieval_reranker_model,
        "revision": settings.retrieval_reranker_revision,
        "runtime_checks": {
            "num_labels": model.config.num_labels,
            "activation": type(models._reranker.activation_fn).__name__,
            "training_mode": model.training,
            "maximum_tokens": models._reranker.max_length or 512,
            "original_pair_tokens": len(encoded["input_ids"][0]),
            "original_saved_logit": trace["candidates"][0]["reranker_raw_logit"],
            "wrapper_batch_logit": baseline,
            "direct_transformers_logit": direct,
            "batch_vs_direct_absolute_difference": abs(baseline - direct),
        },
        "query_variants_same_original_passage": query_records,
        "passage_variants_same_original_query": passage_records,
    }
    destination = ROOT / "evaluations/retrieval/reranker-investigation.json"
    destination.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["runtime_checks"], indent=2))
    for label, records in (("QUERY", query_records), ("PASSAGE", passage_records)):
        for row in records:
            print(
                f"{label} {row['id']}: {row['raw_logit']:.6f} "
                f"(delta {row['delta_from_original']:+.6f})"
            )


if __name__ == "__main__":
    main()
