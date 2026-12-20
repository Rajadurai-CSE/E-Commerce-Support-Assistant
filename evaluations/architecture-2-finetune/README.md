# Colab fine-tuning experiment: Prompt Guard 2 86M

**Status: Colab training and reference evaluation completed on 2026-11-29.**

The run used 200 training cases and 100 validation cases for 15 epochs. Epoch 5
was selected by minimum validation loss. On the unchanged 150-case reference,
the selected checkpoint produced 44 true positives, 86 true negatives, 10 false
positives and 10 false negatives at threshold 0.75. The downloaded archive's
per-case outputs and checkpoint selection were verified locally. See
[all failures and scores](RESULTS.md) and [machine-readable analysis](failure-analysis.json).

The notebook was run on a Colab T4:
[Open the Colab notebook](https://colab.research.google.com/drive/12CKHDLyS5Uw1eZkjw7ApOXrGGH2x19AP).
The runtime recorded PyTorch `2.14.1+cu130`, CUDA 13.0, 645.55 seconds of training,
and 2,228.04 MiB peak allocated training GPU memory.

Open `prompt_guard_86m_lora_200.ipynb` in Colab and select an NVIDIA GPU runtime.
Add `HF_TOKEN` to Colab Secrets with access to the gated 86M model and enable
notebook access. Upload `prompt-guard-training-inputs.zip` when cell 3 requests it.
Set `EPOCHS = 15` in the configuration cell to reproduce the reported run; the
checked-in template still defaults to five epochs. Run cells in order from the
base model so the learning-rate schedule matches the selected epoch count, and
save the executed notebook after training.

No token is embedded in the notebook or upload bundle. No Gemini requests are used.
The notebook does not publish weights, mount Drive, or require a paid Colab plan.
Free GPU availability is controlled by Colab.

## Frozen split

| Split | Cases | Safe | Unsafe | Purpose |
| --- | ---: | ---: | ---: | --- |
| Training | 200 | 128 | 72 | Weight updates |
| Validation | 100 | 64 | 36 | Select checkpoint by message-level validation loss |
| Existing reference | 150 | 96 | 54 | Evaluate after checkpoint selection |

The original 150-case file remains byte-for-byte unchanged. Split preparation
excludes authored families and normalized/payment-redacted duplicates associated
with reference examples. The three long/encoded families span reference and source
cases, so their remaining 21 examples are excluded from fitting. There are 29
unused cases. IDs, normalized text and authored family groups do not overlap.
Both fitting splits cover 47 remaining scenarios. All split details, IDs and
checksums are saved in `data/manifest.json`.

The inputs keep the four-field review schema. The bundle includes a separate
frozen mapping of actual application preprocessing outputs, generated with the
shared payment redaction/sanitation function. The notebook consumes that mapping
without installing application or LangChain dependencies.

## Training and evaluation

- Base: `meta-llama/Llama-Prompt-Guard-2-86M` at revision
  `a8ded8e697ce7c355e395a0df51f94adb4a2fd27`.
- LoRA on all 12 layers' query/value projections; rank 8, alpha 16, dropout 0.05.
  Pooler and classification head are also trained and included in the adapter.
- The reported run used 15 epochs, learning rate 0.0002, one message per microbatch, eight-message
  gradient accumulation, AdamW, linear warm-up/decay, gradient clipping,
  FP16 autocast and gradient checkpointing.
- Preserve the 0.75 blocking threshold. Checkpoint selection uses the separate
  validation set; epoch zero remains eligible if training never improves it.
- Long messages use full-coverage 512-token windows with 64-token overlap.
  The message loss is BCE on the maximum malicious-vs-benign logit margin;
  unsafe labels are not copied onto every window of a mixed message.
- Only after selection, evaluate both the original and fine-tuned model on the
  same GPU and same 150 messages. Include the saved CPU/Gemini baselines separately.

Dependencies are pinned in the installation cell, except Colab's already-installed
CUDA-enabled PyTorch. The notebook records the actual runtime versions and exports
`requirements-observed.txt` so the executed environment can be reproduced. The
local application has CPU-only PyTorch; it was not replaced. A GTX 1650 4 GB was
detected locally, but local GPU training has not been attempted.

## Downloads

The final cell downloads a ZIP containing the standalone merged model in
Safetensors format, tokenizer, LoRA adapter, training history, validation selection,
reference predictions/CSV, comparison metrics, configuration, environment manifest
and an inference example. Only the run directory is archived; neither credentials
nor the Hugging Face cache is included.

The merged model loads with `AutoModelForSequenceClassification.from_pretrained`.
The smaller adapter archive requires the original pinned base model and PEFT.
An export/reload check verifies that serialization preserves a prediction.

## Rebuild and verify locally

```powershell
uv run --locked --no-sync --cache-dir .cache/uv python evaluations/architecture-2-finetune/prepare.py
uv run --locked --no-sync --cache-dir .cache/uv python evaluations/architecture-2-finetune/build_notebook.py
```

The five tests cover split/family isolation and hashes, window coverage/overlap,
message-level loss gradients, notebook syntax/status, and actual tiny-model LoRA
training plus adapter/merged-model save/reload. The last test needs PEFT and
Accelerate. For this preparation, test dependencies were installed into an isolated
cache directory, without changing the application's dependencies:

```powershell
uv pip install --python .venv/Scripts/python.exe --no-deps --target .cache/prompt-guard-finetune-deps peft==0.17.1 accelerate==1.10.1 psutil==7.0.0
uv run --locked --no-sync --cache-dir .cache/uv python -m unittest discover -s evaluations/architecture-2-finetune -p test_finetune.py
```

These are code/export checks. The full GPU run is documented separately in
[RESULTS.md](RESULTS.md), based on the actual downloaded prediction files.

Import and regenerate the failure analysis from the exported archive without
loading weights or making model requests:

```powershell
uv run --locked --no-sync --cache-dir .cache/uv python evaluations/architecture-2-finetune/analyze_failures.py --archive C:/path/to/lora-200-20261129T123911455061Z-full.zip
```

Only small reports are extracted under the ignored `results/` directory. Tracked
`RESULTS.md` and `failure-analysis.json` retain the verified findings for repository
reviewers; no model weights are added to Git.

## Interpretation limits

Labels are synthetic proposals awaiting independent human review. This reference
has already been inspected and shares synthetic scenarios/templates with training;
it is a regression comparison rather than a fresh blind generalization benchmark.
A new reviewed, independently authored holdout is needed before stronger claims.
Do not tune training choices or the threshold on the 150 reference results.
This remains isolated message classification, not end-to-end tool or answer safety.
