# Controlled reranker comparison: Colab results

Completed on 2026-12-05 in the [saved Colab notebook](https://colab.research.google.com/drive/1jBXHb2BFE4tRke8fi5PISVIp9GjI_VJC).
Colab reported no GPU backend available. All four models were evaluated sequentially
in the **same CPU runtime**, with float32 weights, two CPU threads, batch size eight,
two warmups and seven timing repeats. No Gemini calls, training or application
configuration changes were made.

## Results

| Model | Parameters | Original query logit | Expected passage rank | Top-1 across nine query variants | Below-zero target scores (diagnostic only) | p50 / p95 for nine candidates |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| MiniLM L6, current baseline | 22.7M | -1.0987 | 1 | 9/9 | 3/9 | 1,230 / 1,683 ms |
| MiniLM L12 | 33.4M | +1.4362 | 1 | 9/9 | 1/9 | 792 / 805 ms |
| Mixedbread XSmall | 70.8M | -1.2691 | 1 | 9/9 | 8/9 | 1,097 / 1,436 ms |
| BGE Base | 278.0M | -2.3337 | 1 | 9/9 | 6/9 | 2,982 / 4,598 ms |

Raw logits have model-specific scales. A higher number across different models
does not establish higher confidence or accuracy. The below-zero column shows why
a shared uncalibrated acceptance cutoff is unsafe as an evaluation criterion; it
does not measure general model false-negative rates.

## Same wording probes, same original policy passage

| Customer wording | MiniLM L6 | MiniLM L12 | Mixedbread XSmall | BGE Base |
| --- | ---: | ---: | ---: | ---: |
| Original: send my unworn sneakers back; still have tags | -1.0987 | +1.4362 | -1.2691 | -2.3337 |
| Replace “send ... back” with “return” | +0.4078 | +2.2381 | -1.4671 | -0.2062 |
| Replace “unworn” with “unused” | +2.8818 | +3.9228 | -1.1351 | -0.2416 |
| Replace “sneakers” with “footwear” | +2.6863 | +4.2919 | -0.2745 | +0.8215 |
| Remove the sentence about tags | -5.1819 | -1.3401 | -0.7386 | -5.6905 |
| Combined policy vocabulary: return unused footwear; still have tags | +6.2777 | +6.5191 | +0.2225 | +4.2091 |

All four models kept the expected return-eligibility passage ranked first for every
variant against the same nine candidate passages. Nevertheless, each model's raw
score changed with wording. Even MiniLM L12 produced a negative target score when
the tag sentence was removed, while still ranking that policy first.

“Footwear” broadens the category, “unused” and “unworn” are not interchangeable in
every context, and two other probes deliberately change eligibility information.
These are sensitivity probes; the nine rows must not be treated as independent
held-out examples or perfectly equivalent paraphrases.

## Same passage-format probes, same original customer question

| Passage form | MiniLM L6 | MiniLM L12 | Mixedbread XSmall | BGE Base |
| --- | ---: | ---: | ---: | ---: |
| Original policy | -1.0987 | +1.4362 | -1.2691 | -2.3337 |
| Remove only assistant-directed instructions | -1.6017 | +0.6668 | -0.9334 | -2.5246 |
| Policy facts without headings or assistant instructions | -0.1482 | +2.8244 | -1.2477 | -1.6037 |
| Instructions and headings without the policy facts | -9.5087 | -8.1175 | -1.8737 | -7.0753 |
| Unrelated brownie passage | -11.3422 | -11.2866 | -4.7292 | -10.1951 |

Removing assistant instructions helped Mixedbread modestly but lowered the other
three models' scores. Passage cleanup therefore has model-dependent effects and is
not an established universal fix. All models scored the unrelated control below
the original relevant policy; the mixed set contains too few negatives to calibrate
an acceptance threshold.

## What this supports

- The current baseline's negative logit does not mean it failed to identify the best
  passage in this experiment. Its ranking matched every alternative tested.
- Replacing the reranker while retaining a universal zero cutoff can reproduce the
  same false-abstention problem: three of four reject the original relevant passage.
- MiniLM L12 is a candidate for a broader comparison, not a selected production model.
  Its positive original score alone does not prove better relevance calibration.
- The largest tested model delivered no additional top-1 success on this small set
  and had the highest measured latency.

## Limits and next evaluation

This is one already-inspected return-policy intent family, nine preselected candidate
passages, nine related query variants and eight passage variants. It cannot establish
general retrieval accuracy, safety, answer correctness or multilingual behavior.
The candidate sets were frozen rather than regenerated for each query, deliberately
isolating reranking. The earlier 20-query retrieval evaluation was not rerun here.

Timings include input tokenization/length validation, batch preparation and inference,
excluding downloads and model loading. They are from a shared Colab CPU host, seven
samples per model and a fixed model order. L12's faster observed median than L6 may
reflect runtime variability; do not infer an intrinsic architecture speed advantage.
The reported p95 is a descriptive percentile of seven samples, not a production
tail-latency estimate. GPU memory/speed was not measured.

Keep the baseline and evaluate reviewed questions spanning every policy topic, hard
negatives, policy gaps and natural paraphrases. Compare rank quality before any
rejection cutoff, then calibrate acceptance on a separate development set and confirm
the chosen setup on a fresh held-out set. No model switch is justified by score sign.

## Artifacts and verification

- [Full reconstructed report](comparison.json), [summary CSV](summary.csv),
  [query probes](query-variants.csv), [passage probes](passage-variants.csv).
- [Frozen inputs](inputs.json), [model pins](models.json), [runtime versions](environment.json).
- [Captured UI export](colab-ui-export.json), [verification](verification.json),
  [recovery script](recover_ui_report.py), [reproducible notebook](reranker_comparison.ipynb).

The Colab report ZIP was created, but the browser download integration timed out.
The generated JSON was recovered from Colab's visible file editor using the browser
clipboard. Its numeric arrays were transferred and checked against per-model
checksums of the original float64 bytes: all **384 values match exactly**. The input
SHA-256 and all four model pins match the repository, and ranks and timing summaries
were recomputed locally. Repeated query/passage text was restored from the frozen
inputs. This is an audited UI recovery, not a claim that the original ZIP was
downloaded successfully. The executed notebook and original ZIP remain in Colab.
