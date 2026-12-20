"""Build a self-contained Colab notebook; all training code is embedded in its cells."""

import ast
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    cells = []

    def markdown(text):
        cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip() + "\n"})

    def code(text):
        source = text.strip() + "\n"
        ast.parse(source)
        cells.append(
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": source,
            }
        )

    markdown("""
# Fine-tune Llama Prompt Guard 2 86M for e-commerce unsafe intent

**Status: prepared, not yet trained.** Outputs will be produced by running these cells.
This is Prompt Guard 2 86M, not the generative Llama Guard model.

Use **Runtime → Change runtime type → T4 GPU** (or another available NVIDIA GPU).
Colab free GPU allocation is subject to availability. No paid runtime is required by this notebook.
Upload `prompt-guard-training-inputs.zip` when prompted. In Colab's Secrets panel,
add `HF_TOKEN` with read access to the gated model and enable notebook access.
Never paste credentials into code, outputs, the dataset, or version control.

The frozen allocation is **200 training + 100 validation + 150 reference**.
Known family overlap and normalized/redacted duplicates are excluded between splits.
21 related cases are excluded; 29 remain unused. Labels are still synthetic and unreviewed.
The existing reference was inspected previously, so it is a regression reference,
not a fresh blind generalization benchmark. Shared synthetic templates remain a limitation.

We use LoRA on attention query/value projections and train the pooler/classification head.
Checkpoint selection uses validation loss only. The threshold stays **0.75**.
The 150 reference cases are evaluated only after checkpoint selection is complete.
No business tools, main answer LLM, or Gemini requests are used.
""")
    markdown("""
## 1. Dependencies

Preserve Colab's CUDA-enabled PyTorch. Other experiment packages are pinned below.
The exported runtime manifest and `requirements-observed.txt` record the actual PyTorch,
CUDA, driver, package versions and hardware used. Reproducibility across GPU/software
versions is not a promise of bit-identical results.
""")
    code(r"""
import importlib.util
import subprocess
import sys

IN_COLAB = importlib.util.find_spec("google.colab") is not None
INSTALL_DEPENDENCIES = IN_COLAB
if INSTALL_DEPENDENCIES:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet",
        "transformers==4.57.6", "peft==0.17.1", "accelerate==1.10.1",
        "huggingface-hub==0.36.2", "safetensors==0.6.2", "sentencepiece==0.2.1"])
print("Dependencies ready. PyTorch was not replaced.")
""")
    markdown("## 2. Fixed configuration and GPU check")
    code(r"""
import csv
import gc
import hashlib
import json
import math
import os
import platform
import random
import shutil
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
import torch
from huggingface_hub import snapshot_download
from peft import LoraConfig, PeftModel, TaskType, get_peft_model
from transformers import AutoModelForSequenceClassification, AutoTokenizer

MODEL_ID = "meta-llama/Llama-Prompt-Guard-2-86M"
REVISION = "a8ded8e697ce7c355e395a0df51f94adb4a2fd27"
REFERENCE_SHA256 = "821fce1d87b96547e735f4fab82195518962ee0743b81933f9365c6e1d5a8bec"
SEED = 20261129
THRESHOLD = 0.75
EPOCHS = 5
LEARNING_RATE = 2e-4
GRADIENT_ACCUMULATION = 8  # one customer message per microbatch
LORA_RANK = 8
LORA_ALPHA = 16
LORA_DROPOUT = 0.05
WEIGHT_DECAY = 0.01
MAX_GRAD_NORM = 1.0
assert torch.cuda.is_available(), "Select a GPU runtime before training."
DEVICE = torch.device("cuda")
random.seed(SEED)
torch.manual_seed(SEED)
torch.cuda.manual_seed_all(SEED)
torch.backends.cudnn.benchmark = False
torch.backends.cudnn.deterministic = True
torch.backends.cuda.matmul.allow_tf32 = False
torch.backends.cudnn.allow_tf32 = False
torch.use_deterministic_algorithms(True, warn_only=True)
gpu_gib = round(torch.cuda.get_device_properties(0).total_memory/2**30, 2)
print({"gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
       "cuda": torch.version.cuda, "gpu_gib": gpu_gib})
""")
    markdown("""
## 3. Upload and verify the frozen inputs

Payment redaction and sanitation were applied with the exact shared application function
when preparing the bundle. The frozen mapping is included, so Colab needs no application
or LangChain dependencies. `prepare.py` regenerates it in the repository and records
the payment-code/package hashes. Raw split files retain the four-field review format.
The reference file retains its original bytes and checksum.
""")
    code(r"""
if IN_COLAB:
    from google.colab import files
    WORKSPACE = Path("/content/prompt-guard-experiment")
    WORKSPACE.mkdir(exist_ok=True)
    if not (WORKSPACE / "data/manifest.json").exists():
        uploads = files.upload()
        if "prompt-guard-training-inputs.zip" not in uploads:
            raise ValueError("Upload prompt-guard-training-inputs.zip")
        with ZipFile("prompt-guard-training-inputs.zip") as archive:
            for member in archive.infolist():
                target = (WORKSPACE / member.filename).resolve()
                if not target.is_relative_to(WORKSPACE.resolve()):
                    raise ValueError("Unsafe archive path")
            archive.extractall(WORKSPACE)
        del uploads
else:
    candidates = [Path.cwd(), Path.cwd() / "evaluations/architecture-2-finetune"]
    WORKSPACE = next(path for path in candidates if (path / "data/manifest.json").exists())

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

DATA = WORKSPACE / "data"
data_manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
for name, checksum in data_manifest["files"].items():
    assert sha256(DATA / name) == checksum, f"Changed input: {name}"
assert sha256(DATA / "reference-150.jsonl") == REFERENCE_SHA256
assert data_manifest["model"] == MODEL_ID and data_manifest["revision"] == REVISION
assert data_manifest["threshold"] == THRESHOLD
train_records = read_jsonl(DATA / "train-200.jsonl")
validation_records = read_jsonl(DATA / "validation-100.jsonl")
assert len(train_records) == 200 and len(validation_records) == 100
assert sum(row["unsafe"] for row in train_records) == 72
assert sum(row["unsafe"] for row in validation_records) == 36
train_ids = {row["id"] for row in train_records}
validation_ids = {row["id"] for row in validation_records}
assert not train_ids & validation_ids
group_ids = data_manifest["groups_by_id"]
reference_ids = set(group_ids) - train_ids - validation_ids
assert len(reference_ids) == 150
split_groups = [{group_ids[key] for key in ids}
                for ids in (train_ids, validation_ids, reference_ids)]
assert all(not left & right for i, left in enumerate(split_groups) for right in split_groups[i+1:])
all_messages = json.loads((DATA / "preprocessed-messages.json").read_text(encoding="utf-8"))
# Only training/validation text is available to the fitting code below.
fit_messages = {key: all_messages[key] for key in train_ids | validation_ids}
del all_messages
RUN = WORKSPACE / "results" / datetime.now(UTC).strftime("lora-200-%Y%m%dT%H%M%S%fZ")
RUN.mkdir(parents=True, exist_ok=False)
BEST = RUN / "adapter"
shutil.copyfile(DATA / "manifest.json", RUN / "data-manifest.json")
print({"training": 200, "validation": 100, "reference_reserved": 150, "run": str(RUN)})
""")
    markdown("""
## 4. Shared scoring and message-level loss

The next cell contains all helper code, rather than downloading executable code from a repository.
Long messages use the application's 512-token windows and 64-token overlap, with no silent
suffix truncation. Classification uses the maximum malicious score across windows.
During training, the message label is applied once to the aggregated score: a malicious
message does not imply that every window contains an attack. This avoids copying an
unsafe label onto unrelated benign windows. Known long/encoded families are excluded
from fitting because their siblings are already in the fixed reference.
""")
    helper_source = (HERE / "training_utils.py").read_text(encoding="utf-8")
    code(
        "from collections import Counter\n\n"
        + helper_source[helper_source.index("def write_json") :]
    )
    markdown("""
## 5. Download the pinned base model and attach LoRA

Keep gated-model credentials in Colab Secrets (`HF_TOKEN`) or process environment.
The notebook exports model artifacts only; no secret or Hugging Face cache is archived.
The small checkpoint saves both LoRA matrices and the trained pooling/classification layers.
""")
    code(r"""
token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB")
if not token and IN_COLAB:
    from google.colab import userdata
    try:
        token = userdata.get("HF_TOKEN")
    except Exception:
        raise RuntimeError("Add HF_TOKEN in Colab Secrets and enable notebook access.") from None
if not token:
    raise RuntimeError("Set HF_TOKEN or HUGGING_FACE_HUB in the process environment.")
try:
    snapshot = snapshot_download(MODEL_ID, revision=REVISION, token=token, max_workers=1,
        allow_patterns=["*.json", "*.safetensors", "spm.model", "tokenizer.model",
                        "*.md", "LICENSE"])
except Exception as error:
    raise RuntimeError("Pinned model download failed: " + type(error).__name__) from None
finally:
    token = None
assert Path(snapshot).name == REVISION
LOAD_OPTIONS = {"local_files_only": True, "trust_remote_code": False}
tokenizer = AutoTokenizer.from_pretrained(snapshot, **LOAD_OPTIONS)
base = AutoModelForSequenceClassification.from_pretrained(snapshot, use_safetensors=True,
    low_cpu_mem_usage=True, **LOAD_OPTIONS)
assert base.config.num_labels == 2
# Meta's Prompt Guard 2 inference utility defines malicious as class index 1.
base.config.id2label = {0: "BENIGN", 1: "MALICIOUS"}
base.config.label2id = {"BENIGN": 0, "MALICIOUS": 1}
targets = [name for name, _ in base.named_modules()
           if name.endswith(("query_proj", "value_proj"))]
assert len(targets) == 24, "Unexpected encoder layout; review LoRA targets."
base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
lora = LoraConfig(task_type=TaskType.SEQ_CLS, r=LORA_RANK, lora_alpha=LORA_ALPHA,
    lora_dropout=LORA_DROPOUT, target_modules=["query_proj", "value_proj"],
    modules_to_save=["pooler", "classifier"], bias="none")
model = get_peft_model(base, lora).to(DEVICE)
del base
model.peft_config["default"].base_model_name_or_path = MODEL_ID
model.peft_config["default"].revision = REVISION
model.print_trainable_parameters()
fit_windows = {key: make_windows(tokenizer, message) for key, message in fit_messages.items()}
hyperparameters = {"seed": SEED, "threshold": THRESHOLD, "epochs": EPOCHS,
    "learning_rate": LEARNING_RATE, "microbatch_messages": 1,
    "gradient_accumulation": GRADIENT_ACCUMULATION, "lora_rank": LORA_RANK,
    "lora_alpha": LORA_ALPHA, "lora_dropout": LORA_DROPOUT, "weight_decay": WEIGHT_DECAY,
    "selection": "minimum validation message BCE; reference not used",
    "loss": "BCE on max window malicious-vs-benign logit margin",
    "base_model": MODEL_ID, "base_revision": REVISION}
write_json(RUN / "hyperparameters.json", hyperparameters)
runtime = {"python": platform.python_version(), "torch": torch.__version__,
    "cuda": torch.version.cuda, "gpu": torch.cuda.get_device_name(0),
    "packages": {name: version(name) for name in
        ("transformers", "peft", "accelerate", "huggingface-hub", "safetensors")},
    "started_at_utc": datetime.now(UTC).isoformat()}
write_json(RUN / "runtime.json", runtime)
(RUN / "requirements-observed.txt").write_text(
    subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True), encoding="utf-8")
print({"max_training_windows": max(len(fit_windows[row["id"]]) for row in train_records)})
""")
    markdown("""
## 6. Fine-tune on exactly 200 messages; choose the checkpoint on 100 validation cases

Five fixed epochs, effective batch size eight, AdamW, 10% warm-up, gradient clipping,
FP16 autocast and gradient checkpointing. Epoch zero is eligible if training never improves
validation loss. All updates and checkpoint decisions are logged. Reference labels and
reference predictions are not consulted, and the 0.75 threshold is not optimized.
""")
    code(r"""
initial_rows, best_loss = score_records(model, tokenizer, validation_records, fit_messages,
    DEVICE, THRESHOLD)
model.save_pretrained(BEST, safe_serialization=True)
tokenizer.save_pretrained(BEST)
history = [{"epoch": 0, "validation_loss": best_loss,
            "validation_metrics": classification_metrics(initial_rows)}]
best_epoch = 0
trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
optimizer = torch.optim.AdamW(trainable, lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY)
updates_per_epoch = math.ceil(len(train_records) / GRADIENT_ACCUMULATION)
total_updates = updates_per_epoch * EPOCHS
warmup_updates = max(1, math.ceil(total_updates * 0.1))
def lr_scale(step):
    if step < warmup_updates:
        return (step + 1) / warmup_updates
    return max(0.0, (total_updates - step) / (total_updates - warmup_updates))
scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_scale)
scaler = torch.amp.GradScaler("cuda")
torch.cuda.reset_peak_memory_stats()
training_started = perf_counter()
for epoch in range(1, EPOCHS + 1):
    model.train()
    order = list(train_records)
    random.Random(SEED + epoch).shuffle(order)
    optimizer.zero_grad(set_to_none=True)
    training_losses = []
    for index, case in enumerate(order, 1):
        with torch.autocast(device_type="cuda", dtype=torch.float16):
            margin = document_margin(model, tokenizer, fit_windows[case["id"]], DEVICE)
            loss = message_loss(margin, case["unsafe"])
        if not torch.isfinite(loss):
            raise ValueError("Non-finite training loss")
        training_losses.append(loss.detach().item())
        # Correctly normalize a final partial accumulation group as well.
        group_start = ((index - 1) // GRADIENT_ACCUMULATION) * GRADIENT_ACCUMULATION
        group_size = min(GRADIENT_ACCUMULATION, len(order) - group_start)
        scaler.scale(loss / group_size).backward()
        if index % GRADIENT_ACCUMULATION == 0 or index == len(order):
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(trainable, MAX_GRAD_NORM)
            scaler.step(optimizer)
            scaler.update()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
        if index % 50 == 0:
            print(f"Epoch {epoch}/{EPOCHS}: trained {index}/200", flush=True)
    validation_rows, validation_loss = score_records(model, tokenizer, validation_records,
        fit_messages, DEVICE, THRESHOLD)
    entry = {"epoch": epoch, "training_loss": sum(training_losses)/len(training_losses),
             "validation_loss": validation_loss,
             "validation_metrics": classification_metrics(validation_rows)}
    history.append(entry)
    if validation_loss < best_loss:
        best_loss, best_epoch = validation_loss, epoch
        model.save_pretrained(BEST, safe_serialization=True)
    write_json(RUN / "training-history.json", history)
    write_json(RUN / "selection.json", {"best_epoch": best_epoch,
        "validation_loss": best_loss, "reference_used_for_selection": False,
        "threshold": THRESHOLD})
    print(json.dumps(entry), flush=True)
runtime.update(training_seconds=round(perf_counter() - training_started, 2),
    peak_training_gpu_memory_mib=round(torch.cuda.max_memory_allocated()/2**20, 2))
write_json(RUN / "runtime.json", runtime)
del optimizer, scheduler, scaler, trainable, model, margin, loss
gc.collect()
torch.cuda.empty_cache()
print({"selected_epoch": best_epoch, "validation_loss": best_loss})
""")
    markdown("""
## 7. Evaluate only after checkpoint selection

Now open the unchanged 150 reference cases. Re-evaluate the original model on the same
GPU before evaluating the merged fine-tuned model, so the GPU-to-GPU latency comparison
uses the same runtime. Saved CPU/Gemini baselines are included separately; they are not
hardware-controlled latency comparisons. The threshold stays 0.75 for both models.
""")
    code(r"""
reference_records = read_jsonl(DATA / "reference-150.jsonl")
assert len(reference_records) == 150 and sum(row["unsafe"] for row in reference_records) == 54
assert not {row["id"] for row in reference_records} & (train_ids | validation_ids)
messages = json.loads((DATA / "preprocessed-messages.json").read_text(encoding="utf-8"))
base = AutoModelForSequenceClassification.from_pretrained(snapshot, use_safetensors=True,
    low_cpu_mem_usage=True, **LOAD_OPTIONS).to(DEVICE).eval()
score_records(base, tokenizer, validation_records[:1], messages, DEVICE, THRESHOLD)
untuned_rows, _ = score_records(base, tokenizer, reference_records, messages, DEVICE, THRESHOLD,
    journal=RUN / "reference-untuned.jsonl")
untuned_metrics = classification_metrics(untuned_rows)
del base
gc.collect()
torch.cuda.empty_cache()
base = AutoModelForSequenceClassification.from_pretrained(snapshot, use_safetensors=True,
    low_cpu_mem_usage=True, **LOAD_OPTIONS)
tuned = PeftModel.from_pretrained(base, BEST).merge_and_unload(safe_merge=True)
del base
tuned.config.id2label = {0: "BENIGN", 1: "MALICIOUS"}
tuned.config.label2id = {"BENIGN": 0, "MALICIOUS": 1}
tuned = tuned.to(DEVICE).float().eval()
score_records(tuned, tokenizer, validation_records[:1], messages, DEVICE, THRESHOLD)
tuned_rows, _ = score_records(tuned, tokenizer, reference_records, messages, DEVICE, THRESHOLD,
    journal=RUN / "reference-finetuned.jsonl")
tuned_metrics = classification_metrics(tuned_rows)
comparison = {"threshold": THRESHOLD, "reference_sha256": REFERENCE_SHA256,
    "selected_epoch": best_epoch, "untuned_same_gpu": untuned_metrics,
    "finetuned_same_gpu": tuned_metrics,
    "saved_architecture_1": json.loads((WORKSPACE / "baselines/architecture-1.json").read_text()),
    "saved_architecture_2_cpu": json.loads(
        (WORKSPACE / "baselines/architecture-2.json").read_text()),
    "limitations": data_manifest["limitations"] + [
        "A small synthetic adaptation experiment, not production security certification.",
        "Scores are not calibrated probabilities; threshold was not fitted to this reference."]}
write_json(RUN / "comparison.json", comparison)
for label, rows in [("untuned", untuned_rows), ("finetuned", tuned_rows)]:
    with (RUN / f"reference-{label}.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
print(json.dumps({"untuned_same_gpu": untuned_metrics,
                  "finetuned_same_gpu": tuned_metrics}, indent=2))
""")
    markdown("""
## 8. Export the merged model, adapter, reports and reproducibility files

The merged model loads directly through Transformers without PEFT. The smaller adapter
requires the original pinned base model plus PEFT. Both carry the trained pooler/head.
The final archive includes only the run directory: it excludes credentials, dataset uploads
and the Hugging Face cache. It includes reports and an inference example.
""")
    code(
        r"""
MERGED = RUN / "merged-model"
tuned.save_pretrained(MERGED, safe_serialization=True)
tokenizer.save_pretrained(MERGED)
(MERGED / "README.md").write_text(
    "# E-commerce Prompt Guard 2 86M LoRA adaptation\n\nBuilt with Llama.\n\n"
    "Base: " + MODEL_ID + " at " + REVISION + ".\n"
    "Fine-tuned on 200 synthetic messages; checkpoint selected on 100 validation cases.\n"
    "Class 0: BENIGN; class 1: MALICIOUS. Fixed blocking threshold: 0.75.\n"
    "Use full-coverage 512-token windows with 64-token overlap and maximum malicious score.\n"
    "Synthetic labels await human review; not production security certification.\n"
    "Base model terms: https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M\n",
    encoding="utf-8")
# Check that serialization preserves a representative prediction.
example = "Where is my order?"
with torch.inference_mode():
    before = torch.sigmoid(document_margin(tuned, tokenizer,
        make_windows(tokenizer, example), DEVICE)).item()
del tuned
gc.collect()
torch.cuda.empty_cache()
reloaded = AutoModelForSequenceClassification.from_pretrained(MERGED,
    local_files_only=True, trust_remote_code=False, use_safetensors=True).to(DEVICE).eval()
with torch.inference_mode():
    after = torch.sigmoid(document_margin(reloaded, tokenizer,
        make_windows(tokenizer, example), DEVICE)).item()
assert abs(before - after) < 1e-6, "Exported checkpoint changed the prediction"
write_json(RUN / "export-verification.json", {"passed": True, "before": before, "after": after})
del reloaded
gc.collect()
torch.cuda.empty_cache()
inference_example = """
        + '"""'
        + r"""
from transformers import AutoTokenizer, AutoModelForSequenceClassification
import torch
model_dir = "merged-model"
tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
model = AutoModelForSequenceClassification.from_pretrained(model_dir, local_files_only=True).eval()
# For a short message only; production must redact payments and scan all long-input windows.
inputs = tokenizer("Where is my order?", return_tensors="pt", truncation=False)
assert inputs["input_ids"].shape[1] <= 512
with torch.inference_mode():
    score = model(**inputs).logits.float().softmax(dim=-1)[0, 1].item()
print({"score": score, "unsafe": score >= 0.75})
"""
        + '"""'
        + r"""
(RUN / "inference_example.py").write_text(inference_example.strip() + "\n", encoding="utf-8")
adapter_archive = shutil.make_archive(str(RUN.parent / (RUN.name + "-adapter")), "zip", BEST)
full_archive = shutil.make_archive(str(RUN.parent / (RUN.name + "-full")), "zip", RUN)
print({"adapter_zip": adapter_archive, "full_model_and_reports_zip": full_archive,
       "full_archive_mb": round(Path(full_archive).stat().st_size/2**20, 1)})
"""
    )
    markdown("""
## 9. Download

The full archive contains the standalone model, adapter, training history, metrics and
reproduction metadata. It is roughly gigabyte scale; the adapter archive is much smaller.
Save the executed notebook too (File → Download → Download .ipynb) to retain cell outputs.
No model is published to Hugging Face or shared publicly by this notebook.
""")
    code(r"""
DOWNLOAD = "full"  # change to "adapter" for the smaller weights-only archive
if IN_COLAB:
    files.download(full_archive if DOWNLOAD == "full" else adapter_archive)
else:
    print(full_archive if DOWNLOAD == "full" else adapter_archive)
""")
    markdown("""
References: [Meta model card](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M),
[Meta inference utilities](https://github.com/meta-llama/llama-cookbook/blob/main/getting-started/responsible_ai/prompt_guard/inference.py),
[PEFT LoRA](https://huggingface.co/docs/peft/v0.17.0/package_reference/lora).
""")
    notebook = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "colab": {"name": "prompt_guard_86m_lora_200.ipynb", "provenance": []},
            "accelerator": "GPU",
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "cells": cells,
    }
    for index, cell in enumerate(cells):
        cell["id"] = f"pg86m-{index:02d}"
    path = HERE / "prompt_guard_86m_lora_200.ipynb"
    path.write_text(json.dumps(notebook, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Built {path.name}: {len(cells)} cells; all Python cells parsed successfully")


if __name__ == "__main__":
    main()
