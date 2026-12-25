# Still — Bounded chunks and hybrid policy retrieval

The document tool searches authored store policies with the full sanitized question.
The planner can append conversation context for a follow-up; it cannot replace the
current question with a shorter keyword-only query. Payment redaction applies before
embedding, BM25, reranking, model context and tool traces.

```text
Current question + optional follow-up context
                    |
PostgreSQL: currently applicable global / verified seller policies
                    |
          +---------+---------+
          |                   |
       BM25 top 8       FAISS cosine top 8
          |                   |
          +---- RRF, k=60 -----+
                    |
             up to 10 candidates
                    |
          cross-encoder reranking
                    |
       relevance cutoff → at most 3 passages
                    |
       optional passage screening → answer LLM
```

## Chunking and storage

`chunking.py` parses Markdown blocks rather than splitting on arbitrary character
positions. Existing small H2 sections retain their original content and citation IDs.
Oversized sections split at block boundaries; inherited document, section and deeper
headings count toward the **2,000-character total**. Child chunks carry `section_index`,
`subchunk_index` and `heading_path`. The parent document retains its complete source;
retrieval never expands a child into an unbounded parent.

Oversized tables split between whole rows. Each child repeats the table header and
adjacent buffered prose / following paragraph conservatively, because these may qualify
the rows. Long lists split between complete list items. An indivisible paragraph,
list item, code block, or table row that cannot fit with its context fails ingestion
with a source-restructuring error. No suffix or policy condition is silently discarded.
This is structural preservation, not a guarantee that every distant cross-reference
has been resolved; authored policies still need review.

The additive `0004_hybrid` migration adds lineage columns to `commerce.policy_chunks`
and creates `commerce.policy_chunk_embeddings`:

| Field | Purpose |
| --- | --- |
| `chunk_id` | Foreign key to the citable child chunk |
| `model`, `revision` | Exact embedding model identity |
| `preprocessing_version` | Version of payment redaction / normalization inputs |
| `input_hash` | SHA-256 of the exact sanitized embedding input |
| `embedding` | 384-dimensional PostgreSQL `REAL[]` |

The model/revision/preprocessing tuple is unique per chunk. Embedding backfill is
explicit, transactionally committed and idempotent. Index commands serialize through
a PostgreSQL advisory lock. Retired chunks remain citable; applicable and future
versions are prepared for retrieval. Changed chunk content produces a new source
version during normal ingestion rather than overwriting historical citations.

FAISS `IndexFlatIP` searches normalized vectors, giving exact cosine similarity.
Embeddings persist in PostgreSQL; FAISS objects are disposable in-memory caches
(four eligible vector matrices per process). BM25 caches up to eight scoped corpora.
There are no pickle files, second vector database or background index synchronization
jobs. A changed eligible matrix builds a complete replacement index before use.
Restarting the process rebuilds indexes from stored embeddings without re-embedding.

This design deliberately targets the small policy corpus. Search refuses more than
10,000 eligible chunks rather than loading an unbounded corpus. At larger scale,
measure memory/latency and evaluate a dedicated index lifecycle or pgvector.

## Applicability and relevance

Both retrievers receive the same complete sanitized query. SQL first selects chunks
whose policy is effective now and whose seller is global or matches the verified
seller argument. Filtering documents does not remove text from the query. Seller
scope must come from backend context, never a customer-supplied claim. The current
document tool has no verified single-seller context and therefore searches global
policies; the service supports an explicit verified `seller_id` for future callers.

The planner's topic label is only a trace hint by default. Setting
`ECOMMERCE_RETRIEVAL_FILTER_TOPIC=true` enables the existing optional hard topic
filter; it can reduce recall on questions spanning returns, refunds and shipping.
The CLI's explicit `--topic` option always requests that filter.

The embedding model is `sentence-transformers/multi-qa-MiniLM-L6-cos-v1` at revision
`b207367332321f8e44f96e224ef15bc607f4dbf0`. The reranker is
`cross-encoder/ms-marco-MiniLM-L6-v2` at revision
`233902d25c440f23af6f7d6e94d2946bac0bee0a`. Both run locally on CPU with safetensors,
no remote code, and no runtime downloads. They are English-oriented relevance
models, not prompt-injection detectors or authorization checks.

Result `score` is now a **raw cross-encoder relevance logit**, which can be negative
or greater than one. The initial minimum is `0.0`; this is not a probability and has
no relationship to Prompt Guard's maliciousness threshold. Calibrate it with a
reviewed retrieval dataset before treating it as a production acceptance criterion.

The output retains the existing six fields: `document_id`, `chunk_id`, `title`,
`content`, `reference`, `score`. Rejected low-relevance passages are not returned just
to fill three slots. Missing/stale embeddings, unavailable dependencies/models and
oversized inputs produce safe retrieval errors. The [tool registry](phase-3-agent-tools.md)
returns no evidence on a failed search. A search failure alone cannot enable a handoff.
Provider input windows are checked before embedding and reranking; the 2,000-character
cap does not guarantee a token fit for all languages or punctuation-heavy text.
Search queries over 2,000 sanitized characters are also rejected explicitly.

The previous PostgreSQL FTS implementation remains an explicit diagnostic baseline
via `ECOMMERCE_RETRIEVAL_MODE=fts`. Hybrid failures never silently switch methods.

## Setup and updates

Run from the repository root. Credentials are loaded into the process through `uv`;
the commands do not print or rewrite the local environment file.

```powershell
uv sync --locked --all-packages --extra retrieval
uv run --locked --no-sync --env-file ecommerce/backend/.env ecommerce-db upgrade
uv run --locked --no-sync --env-file ecommerce/backend/.env ecommerce-retrieval prepare
uv run --locked --no-sync --env-file ecommerce/backend/.env ecommerce-retrieval index
uv run --locked --no-sync --env-file ecommerce/backend/.env ecommerce-retrieval status
uv run --locked --no-sync --env-file ecommerce/backend/.env ecommerce-retrieval search --query "Can I send my unworn sneakers back?"
```

`prepare` downloads the two pinned public models once, using `HF_TOKEN` or the
existing `HUGGING_FACE_HUB` environment alias when present. A GPU, C++ build tools,
pgvector and paid model requests are unnecessary. Normal application startup never
downloads models, ingests source versions or writes embeddings.

After policy edits, run `ecommerce-retrieval index` again. It ingests authored sources,
hydrates lineage on unchanged legacy chunks, and embeds only missing/changed inputs.
After embedding model/revision changes, prepare the new weights and rerun indexing.
All processes serving queries must use the same model settings and shared model cache.

### Diagnosing `retrieval_unavailable`

Run `ecommerce-retrieval status` with the API's environment. In hybrid mode it performs a
read-only search through the current embeddings, MiniLM, FAISS and the reranker. A ready
database alone cannot establish that the weights are available. The probe reports counts
without printing policy text. In the application log, `ai.tool_failed` includes a
`retrieval_error` field identifying the underlying failure.

| Diagnostic | Recovery |
| --- | --- |
| `retrieval_models_not_ready` | Install the retrieval extra and run `prepare` for this checkout. |
| `retrieval_index_not_ready` | Run `index` to prepare current policy chunks and embeddings. |
| `retrieval_faiss_unavailable` | Check the retrieval extra and FAISS installation. |
| `retrieval_schema_not_ready` | Apply the commerce migrations before indexing. |

The default cache is `.cache/huggingface` at the repository root. Git excludes it, so
copying or cloning the source tree can leave a working database without local models.
Relative `ECOMMERCE_RETRIEVAL_CACHE_DIR` paths resolve from the repository root in a
source checkout. Use the same absolute directory in each checkout to share prepared
weights. Changing the cache location alone does not require re-indexing.

## Verification and reproducible smoke evaluation

```powershell
uv run --locked --no-sync pytest ecommerce/backend/tests/test_retrieval.py -q
uv run --locked --no-sync --env-file ecommerce/backend/.env pytest ecommerce/backend/tests/test_hybrid_search.py ecommerce/backend/tests/test_knowledge.py --postgres -q
uv run --locked --no-sync --env-file ecommerce/backend/.env python scripts/evaluate_retrieval.py
```

The integration tests use actual PostgreSQL and FAISS with controlled embeddings
and relevance scores to isolate authorization, version and freshness behavior.
The smoke script uses the **real pinned embedding and reranking models** against the
same database and compares hybrid retrieval with FTS. It writes
`evaluations/retrieval/results.json` containing passage ranks, scores and latency.
That historical 20-question set covered the former six policy documents, paraphrases, known policy
gaps and four unrelated questions. Expected sections remain synthetic labels for
review; this is a retrieval smoke evaluation, not a guardrail or answer-quality
benchmark. Latency excludes separately recorded model warmup. No Gemini calls occur.

The initial run passed 18/20 smoke checks; the zero-logit relevance cutoff caused
two false abstentions despite retrieving the expected chunks. The FTS baseline
passed 20/20 on this small set. See the [measured results and limitations](../evaluations/retrieval/RESULTS.md)
before interpreting the new pipeline as a retrieval-quality improvement.

## Still policy rewrite

The six customer-facing Still policies cover payments, refunds, returns, shipping, receiving deliveries and sellers. Shipping and Delivery and [Receiving Your Delivery](../ecommerce/data/policies/receiving.md) share the `shipping` topic. The support workflow source is retired during explicit ingestion, with old citations preserved. See [policy content and update commands](policies.md). The historical smoke labels and frozen reranker inputs predate this rewrite and must not be treated as current acceptance labels or silently overwritten.
