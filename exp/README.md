# Policy dataset experiment

One shared pipeline generates questions from frozen policy chunks, pools candidate
evidence, and labels candidates directly against each question using Ragas and Groq.
There are no reference answers. The one-chunk pilot and its superseded workbooks have
been removed; its reusable tools now live directly in this directory.

```text
exp/
  prepare.py             # Read-only snapshot and candidate pooling
  run_dataset.py         # Question generation, Groq labeling, checkpoint resume
  verify_dataset.py      # Offline validation, including incomplete progress
  build_workbook.mjs     # Questions and Evidence Excel export
  run_paths.py           # Shared paths and run-name validation
  tests/test_resume.py   # Offline resume regression checks
  requirements.txt
  requirements.lock.txt  # Exact experiment Python dependencies
  .env                   # Ignored Groq credentials
  .venv/                 # Shared experiment Python environment, ignored
  node_modules/          # Junction to bundled spreadsheet dependencies, ignored
  runs/
    all-policies/
      README.md
      prompts/           # Frozen prompts for this run
      data/              # Snapshot, questions, labels, requests and checkpoints
      migration.json     # SHA-256 inventory captured during consolidation
```

## Current saved run

`runs/all-policies` has five policies, 34 source chunks and 204 questions. Six questions
come from each source: two direct, two paraphrases and two scenarios. Labels are saved
for 132 questions, covering 1,141 question–chunk pairs; 72 questions remain pending.
The candidate pools contain 1,730 pairs in total. These are LLM labels validated for
structure, membership and exact quotations; they have not been human-validated.

Questions were generated with `openai/gpt-oss-120b`. The current judge is
`openai/gpt-oss-20b`; the earlier partial 120B judge outputs are preserved separately.
The saved manifest selects the correct model for each stage. Changing judge models
requires a separate run so that saved labels cannot be overwritten accidentally.

## Check progress without model calls

Run these from the repository root:

```powershell
.venv/Scripts/python.exe -B exp/verify_dataset.py --run all-policies --allow-incomplete
exp/.venv/Scripts/python.exe -B exp/run_dataset.py annotate --run all-policies --dry-run
```

The first command validates saved data, source quotes, prompt hashes, candidate
membership and completed checkpoints. The second exercises the actual annotation
resume path in cache-only mode: no Groq calls and no dataset writes. It reports which
questions can be reused and which batches still need requests.

Run the offline regression checks with:

```powershell
exp/.venv/Scripts/python.exe -B -m unittest discover -s exp/tests -v
```

## Resume the remaining evidence labels

```powershell
exp/.venv/Scripts/python.exe -B exp/run_dataset.py annotate --run all-policies --workers 1 --call-interval 15 --timeout 120
```

The shared `.env` supplies `GROQ_API_KEY`. An optional run-local `.env` can override
configuration. Existing model choices come from the saved manifest; `--model` is an
explicit override. Never print or commit credentials.

Uncached HTTP attempts, including framework retries and corrections, have a minimum
15-second gap. Provider Retry-After and token-bucket reset waits may make that gap
longer. The timeout is 120 seconds and SDK retries are disabled. Daily quota exhaustion
stops the run safely; a delay between requests cannot remove a daily token limit.

Completed batches are checked against the exact question texts, candidate sets,
catalog text, model and prompt. Incomplete batches reuse saved raw/parsed calls where
possible. Corrections target only missing or invalid pairs. Truncated batches split.
Existing labels remain in the progress file while checkpoints are replayed.

## Other pipeline stages

The preparation commands use the application environment for its database and
retrieval dependencies. Generation and annotation use the separate experiment
environment for Ragas, Instructor, Pydantic and the Groq-compatible client.

```powershell
.venv/Scripts/python.exe -B exp/prepare.py snapshot --run all-policies
exp/.venv/Scripts/python.exe -B exp/run_dataset.py generate --run all-policies
.venv/Scripts/python.exe -B exp/prepare.py pool --run all-policies
```

Existing snapshots, questions and pools are reused. Preparation never writes to the
application database. Pooling combines the source, BM25 top five, dense top five,
RRF top five, adjacent sections and two similar siblings. Candidate origins and
scores are withheld from the judge. Outside-pool chunks remain unjudged.

To change source content or prompts, create a new run under `runs/<name>` with copied
prompts and use `--run <name>`. Do not edit frozen prompts for a partially completed run.

## Excel export after annotation completes

Use the Codex bundled Node executable (or bind its path to `$datasetNode`):

```powershell
& $datasetNode exp/build_workbook.mjs --run all-policies
.venv/Scripts/python.exe -B exp/verify_dataset.py --run all-policies --workbook golden-policies.xlsx
```

The builder uses `@oai/artifact-tool` from the bundled runtime through `exp/node_modules`.
It exports `runs/all-policies/golden-policies.xlsx` with Questions and Evidence sheets.
It refuses incomplete labels and preserves existing workbooks unless `--overwrite`
is explicitly supplied. No final all-policy workbook has been exported yet.

## Recreate the experiment environment

```powershell
uv venv exp/.venv --python .venv/Scripts/python.exe
uv pip sync --python exp/.venv/Scripts/python.exe exp/requirements.lock.txt
```

Use `--offline` with `uv pip sync` when all locked packages are cached. The environment
was rebuilt at this path rather than moved, so executable launchers do not depend on
the deleted pilot directory. The application dependencies are unchanged.

`data/calls`, `requests`, `http_responses`, `completed_batches`, `quote_alignments`,
`membership_filters`, and `failures` are retained for resume and audit. They are not
duplicate pipeline code. `migration.json` records their original hashes so the move
can be checked independently. Do not remove them before finishing this run.

This pipeline creates the dataset only. Retriever/reranker metric evaluation is a
separate stage and has not been run.
