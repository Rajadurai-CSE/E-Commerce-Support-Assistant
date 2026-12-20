# Initial hybrid retrieval smoke evaluation

The reproducible [20-case set](cases.json) covers 16 questions about six authored
policies and four unrelated questions. [Full results](results.json) include returned
passages and all reranked candidate IDs/scores. Labels are synthetic and await review.

| Measurement | Previous PostgreSQL FTS | BM25 + FAISS + reranker |
| --- | --- | --- |
| Expected section found in top 3, relevant questions | 16/16 | 14/16 |
| Reciprocal rank averaged over relevant questions | 0.875 | 0.875 |
| Unrelated questions returning no passages | 4/4 | 4/4 |
| Overall smoke checks passed | 20/20 | 18/20 |
| Warm p50 query latency | 3.63 ms | 161.53 ms |
| Warm p95 query latency | 10.06 ms | 186.92 ms |

Latency includes the database and retrieval stages, excludes separately recorded
model warmup, and comes from one local CPU run. This tiny set does not establish
that either architecture is generally better. Neither stage calls Gemini.

## Remaining weaknesses

Both hybrid misses are **false abstentions from the initial relevance cutoff**,
not missing index entries:

- `returns-paraphrase`: "Can I send my unworn sneakers back? I still have the tags."
  The correct return-eligibility chunk ranked first, but its cross-encoder logit
  was **-1.0987**, below the initial cutoff of **0.0**.
- `shipping-deadline`: "How do you decide the delivery due date when my order has
  multiple parcels?" The required delivery-promises chunk ranked second with
  **-0.2530**, behind the split-shipment chunk at **-0.1256**. Both were discarded.

The cross-encoder score is an uncalibrated real-valued relevance logit. Zero is not
a universally correct boundary. The four unrelated examples scored around -11,
but four easy negative examples are insufficient to select a reliable threshold.
The initial cutoff remains recorded and configurable; it has not been lowered just
to pass this smoke set. The backend therefore honestly returns no evidence for
these two valid requests until relevance acceptance is calibrated.

Before claiming improved retrieval quality, collect and review a separate calibration
set with paraphrases, policy gaps, related-but-unanswerable questions and hard
negatives. Select the cutoff on that set, then evaluate once on a held-out set.
Evaluate answer support and citation faithfulness separately from retrieval ranks.

## Implementation verification

- The additive migration is applied and Alembic reports no pending model changes.
- All 21 existing chunks were embedded; all original citation IDs were preserved.
- Scope/freshness tests use real PostgreSQL and FAISS with controlled model outputs.
- The full regression suite passed with 225 tests and five optional checks skipped.
  Those counts are separate
  from the 20-case real-model smoke evaluation, which has the two failures above.

Reproduce from the repository root after following [setup](../../docs/retrieval.md):

```powershell
uv run --locked --no-sync --env-file ecommerce/backend/.env python scripts/evaluate_retrieval.py
```

The smoke script returns exit code 1 while any hybrid acceptance check fails and
still saves the complete report. This is intentional; implementation test success
must not hide model-quality limitations.

## Controlled investigation of the return-paraphrase miss

[Probe results](reranker-investigation.json) and the reproducible
[diagnostic script](../../scripts/investigate_reranker.py) use the original saved
question/passage and the same pinned cached model. No application settings, source
policies or embeddings were changed. This examines one pair's sensitivity, not
general model quality or a replacement acceptance threshold.

The original pair is only **97 tokens**, below the 512-token input window.
The single-output head is evaluated with Identity activation and evaluation mode.
A direct Transformers call and the wrapper agree to approximately `1.2e-7`.
The saved original score is reproduced within `2.1e-6`. These checks show no evidence
of truncation, dropout, a swapped output class, or an activation-conversion error.

With the original passage fixed:

| Query intervention | Raw logit |
| --- | --- |
| Original customer message | -1.0987 |
| Replace “send my unworn sneakers back” with “return my unworn sneakers” | +0.4078 |
| Replace “unworn” with “unused” | +2.8818 |
| Replace “sneakers” with the broader category “footwear” | +2.6863 |
| Combined rewrite: “Can I return unused footwear? I still have the tags.” | +6.2777 |

The first rewrite preserves the intended return request. Other substitutions make
the wording closer to the policy but are not perfect semantic equivalents in every
context: footwear is broader than sneakers, and unused is not always identical to
unworn. The combined result cannot attribute the change to any one word. Nevertheless,
the measurements demonstrate substantial sensitivity to ordinary customer wording.

With the original customer query fixed:

| Passage intervention | Raw logit |
| --- | --- |
| Original passage | -1.0987 |
| Remove Markdown heading markers, preserving heading words | -0.9002 |
| Remove headings | -0.4846 |
| Remove fictional-store framing | -0.4656 |
| Remove only assistant-directed instructions, retaining all policy facts/headings | -1.6017 |
| Policy facts without headings or assistant instructions | -0.1482 |
| Clearly unrelated brownie passage | -11.3422 |

Removing assistant instructions did **not** improve this pair's score; it made it
lower. Formatting and framing affected the score but did not independently cross
the zero cutoff. Therefore, deleting those instructions is not an evidenced fix for
this failure. The policy still ranked above the other original candidate passages.

The evidence supports customer-wording sensitivity plus an uncalibrated acceptance
boundary as the immediate issue. It does not reveal an exact internal explanation
for the learned score. The model's generic MS MARCO web-search training is relevant
context, but these probes do not prove a particular training example or loss caused
the behavior. Score acceptance must be calibrated separately from ranking quality.

Reproduce without any database access or Gemini calls:

```powershell
uv run --locked --no-sync python scripts/investigate_reranker.py
```
