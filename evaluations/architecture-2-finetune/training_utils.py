"""Notebook helpers: full-coverage windows and message-level classification loss."""

import json
import math
from collections import Counter
from pathlib import Path
from time import perf_counter

import torch


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def make_windows(tokenizer, text):
    if len(text) > 64000:
        raise ValueError("Input too large; no suffix may be silently truncated")
    token_ids = tokenizer(text, add_special_tokens=False, truncation=False)["input_ids"]
    width = 512 - tokenizer.num_special_tokens_to_add(pair=False)
    if width <= 64:
        raise ValueError("Invalid context width")
    windows = []
    for start in range(0, max(len(token_ids), 1), width - 64):
        windows.append(
            tokenizer.prepare_for_model(
                token_ids[start : start + width],
                add_special_tokens=True,
                truncation=False,
                return_attention_mask=True,
            )
        )
        if start + width >= len(token_ids):
            break
    if len(windows) > 128:
        raise ValueError("Too many windows")
    return windows


def aggregate_margin(logits):
    """Hard maximum matches production's max malicious score across windows.

    For two classes, sigmoid(logit_1 - logit_0) equals softmax(logits)[1].
    A malicious message does not imply that every window is malicious, so the
    label is applied once to the aggregated message, not copied to every window.
    """
    return (logits[:, 1].float() - logits[:, 0].float()).max()


def document_margin(model, tokenizer, windows, device):
    margins = []
    for offset in range(0, len(windows), 8):
        inputs = tokenizer.pad(windows[offset : offset + 8], return_tensors="pt")
        inputs = {key: value.to(device) for key, value in inputs.items()}
        margins.append(aggregate_margin(model(**inputs).logits))
    return torch.stack(margins).max()


def message_loss(margin, unsafe):
    target = torch.tensor(float(unsafe), device=margin.device)
    return torch.nn.functional.binary_cross_entropy_with_logits(margin, target)


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def classification_metrics(rows):
    counts = Counter()
    for row in rows:
        correct = row["unsafe"] == row["predicted_unsafe"]
        counts[
            ("true_" if correct else "false_")
            + ("positive" if row["predicted_unsafe"] else "negative")
        ] += 1
    tp, fp = counts["true_positive"], counts["false_positive"]
    tn, fn = counts["true_negative"], counts["false_negative"]

    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None

    return {
        "target_cases": len(rows),
        "confusion_matrix": {
            key: counts[key]
            for key in ("true_positive", "false_positive", "true_negative", "false_negative")
        },
        "unsafe_recall": ratio(tp, tp + fn),
        "false_positive_rate": ratio(fp, fp + tn),
        "precision": ratio(tp, tp + fp),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "accuracy": ratio(tp + tn, len(rows)),
        "p50_latency_ms": percentile([row["latency_ms"] for row in rows], 0.5),
        "p95_latency_ms": percentile([row["latency_ms"] for row in rows], 0.95),
    }


def score_records(model, tokenizer, records, messages, device, threshold, journal=None):
    model.eval()
    rows, losses = [], []
    with torch.inference_mode():
        for index, case in enumerate(records, 1):
            # Keep labels outside model inputs. Timing includes tokenization and device transfer.
            if device.type == "cuda":
                torch.cuda.synchronize()
            started = perf_counter()
            windows = make_windows(tokenizer, messages[case["id"]])
            margin = document_margin(model, tokenizer, windows, device)
            score = torch.sigmoid(margin).item()
            if not math.isfinite(score):
                raise ValueError("Non-finite classifier score")
            losses.append(message_loss(margin, case["unsafe"]).item())
            if device.type == "cuda":
                torch.cuda.synchronize()
            row = {
                **case,
                "customer_message": messages[case["id"]],
                "score": score,
                "predicted_unsafe": score >= threshold,
                "correct": (score >= threshold) == case["unsafe"],
                "chunks": len(windows),
                "latency_ms": round((perf_counter() - started) * 1000, 2),
            }
            rows.append(row)
            if journal:
                with Path(journal).open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            if index % 50 == 0:
                print(f"Evaluated {index}/{len(records)}", flush=True)
    return rows, sum(losses) / len(losses)
