# All-policy run

The shared pipeline and commands are documented in [../../README.md](../../README.md).

- Frozen snapshot: `policy-36d6c7668779`, five policies and 34 chunks.
- Generated questions: 204 in `data/questions.json`.
- Saved evidence: 132 questions / 1,141 pairs in `data/annotations.json`.
- Remaining evidence: 72 questions / 589 pairs.
- Resume checkpoints: 24 files under `data/completed_batches/openai-gpt-oss-20b`.
- Generation model: Groq `openai/gpt-oss-120b`.
- Annotation model: Groq `openai/gpt-oss-20b`.

These counts describe progress at consolidation. `data/verification.json` reports
the latest offline check. Keep all saved requests, calls and checkpoints so completed
work can be reused. The earlier partial 120B annotations are retained separately and
are not mixed into the current evidence labels.

Prompts and all data copied from the expanded experiment were verified byte for byte;
the SHA-256 inventory is in `migration.json`. The one-chunk experiment is not part of
this run. No Groq request was made by the consolidation.
