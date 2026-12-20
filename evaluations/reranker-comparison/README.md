# Colab reranker comparison

Status: completed in Colab on 2026-12-05. GPU allocation was unavailable; all four
models ran on the same Colab CPU runtime. See [measured results](RESULTS.md),
[full scores](comparison.json) and [transfer/input verification](verification.json).

[Executed Colab notebook](https://colab.research.google.com/drive/1jBXHb2BFE4tRke8fi5PISVIp9GjI_VJC).

This reuses the Prompt Guard experiment workflow: generate a self-contained notebook,
run in Colab, export JSON/CSV/environment reports in a ZIP, then verify the
predictions locally. The saved nine query variants, eight passage variants
and nine candidate passages are embedded, so an additional input ZIP is unnecessary.

Models are revision-pinned in `models.json`: current MiniLM L6, MiniLM L12,
Mixedbread XSmall and BGE Base. No database, credentials, Gemini requests, training,
paid runtime or production configuration changes are required. Public model weights
are downloaded only in the Colab runtime and are excluded from exported results.

The experiment uses float32, batch size eight, two warmups, seven synchronized timing
repeats and the same full input text for each model. CUDA synchronization and memory
metrics apply only to GPU runs. This run records parameters, input
tokens, latency, peak allocated GPU memory, every candidate rank and raw logit.

The variants form **one intent family**, not nine independent test examples. Some
change category or eligibility facts and must not be counted as equivalent paraphrases.
Raw logits and crossing zero are diagnostics, not comparable model confidence.
Rank consistency and latency can shortlist candidates; a reviewed, broader held-out
set is needed before choosing a production reranker or calibrating a score cutoff.
The models remain separate from the live retrieval pipeline.

Rebuild with ordinary Python; no model packages or downloads are used by the builder:

```powershell
uv run --locked --no-sync python evaluations/reranker-comparison/build_notebook.py
```

Upload `reranker_comparison.ipynb` to Colab and Run all. Select T4 GPU if available;
the template also permits CPU execution. Download the
result ZIP and the executed notebook. All Python cells are syntax-checked when built.

The download integration timed out for this run. We opened the generated
`comparison.json` in Colab's file editor and recovered it through the browser
clipboard. Repeated source text was restored from the frozen inputs. Checksums
computed over the original UI-read float64 values match all 384 recovered values
(324 candidate logits, 32 passage logits and 28 timing samples). The input SHA-256,
four model revisions and all rank/timing summaries were checked locally.
The original ZIP still exists in the Colab runtime; it was not successfully
downloaded and is not claimed as a locally verified original archive.

Rebuild verified local JSON/CSV reports from that captured data without inference:

```powershell
uv run --locked --no-sync python evaluations/reranker-comparison/recover_ui_report.py
```
