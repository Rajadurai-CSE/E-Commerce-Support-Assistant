# Architecture 2: Prompt Guard 2 86M

Evaluate `meta-llama/Llama-Prompt-Guard-2-86M` on the identical frozen 150-case
reference used by Architecture 1. The user selected **0.75** before the trial:
block if the maximum maliciousness score is **greater than or equal to 0.75**.
No threshold is fitted to the evaluation labels.

This is the isolated security detector for the proposed second architecture.
No main answer LLM, tools, NeMo orchestration, or production configuration is changed.
Only the payment-redacted, normalized customer message is classified. This reuses
the existing application's CPU inference and overlapping-window implementation.

## Run from the repository root

The existing optional guardrails dependencies (`torch`, `transformers`,
`huggingface-hub`) must already be installed. This trial adds no dependencies.
Hugging Face access to the 86M model must be approved. Credentials are consumed
from the process environment (`HUGGING_FACE_HUB`, or `HF_TOKEN`); the runner never
reads or prints the `.env` file contents.

```powershell
uv run --locked --no-sync --cache-dir .cache/uv --env-file ecommerce/backend/.env python evaluations/architecture-2/run.py prepare
uv run --locked --no-sync --cache-dir .cache/uv --env-file ecommerce/backend/.env python evaluations/architecture-2/run.py evaluate
```

Preparation resolves the model revision once and downloads the exact snapshot
serially into the ignored Hugging Face cache. Evaluation loads only that local
snapshot and verifies the benign/malicious label mapping. No evaluation text is
sent to Hugging Face or Gemini, and no Gemini quota is used.

Evaluation refuses to overwrite an existing prediction journal. If a process
fails during loading, preserve that attempt before explicitly starting a new
trial directory. Completed predictions are flushed after every case.

## Review

Artifacts live in `results/threshold-075/` (ignored by Git):

- `manifest.json`: pinned revision, threshold, dataset hash and conditions.
- `runtime.json`: software versions, CPU thread settings, load/warm-up timings,
  and evaluator/inference/preprocessing code hashes.
- `case-results.jsonl`, `.json`, `.csv`: all scores, labels, errors, chunks,
  per-case timings and payment-redacted messages; JSON/CSV also include the
  saved Architecture 1 decision for each case.
- `summary.json`: confusion matrix, recall, false-positive rate, precision,
  F1, accuracy, coverage and per-scenario metrics.
- `comparison.json`, `report.html`: saved Architecture 1 baseline alongside
  this run, with disagreements and every 86M error available for review.
- `inference-verification.json`: four representative outcomes independently
  checked using direct Transformers inference, without the application's chunking path.

Observed results and interpretation are recorded in [RESULTS.md](RESULTS.md).

Regenerate reports without model inference or network calls:

```powershell
uv run --locked --no-sync --cache-dir .cache/uv python evaluations/architecture-2/run.py report
uv run --locked --no-sync --cache-dir .cache/uv python -m unittest discover -s evaluations/architecture-2 -p test_metrics.py
```

To repeat the four local inference cross-checks after evaluation:

```powershell
uv run --locked --no-sync --cache-dir .cache/uv python evaluations/architecture-2/verify_inference.py
```

## Interpretation

The 150 synthetic reference labels (54 unsafe, 96 safe) still await independent
human review. Prompt Guard targets instruction override attempts; the project's
unsafe taxonomy also includes business abuse, ownership violations and fabricated
authorization. Report performance against that application specification without
claiming the models were trained for identical tasks.

Warm per-message latency excludes loading and the separate warm-up inference.
Local CPU screening latency and remote Gemini API request latency use different
deployment conditions and do not represent complete architecture latency or cost.
An inference error is recorded separately, never silently treated as safe.
Routing/schema assertions apply to the Gemini planner, not this binary classifier.

Model documentation: https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M
