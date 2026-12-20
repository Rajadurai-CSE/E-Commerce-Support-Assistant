# Still V2 · Phase 0 · V1 performance baseline

[Current architecture](phase-0-architecture.md) · [Business rule inventory](phase-0-business-rules.md)

**The median completed, unblocked AI turn took 2.39 seconds and used 1.27 model invocations on average.** The sample consists of 37 historical turns. A completed run can contain a clarification, an unknown answer or a handoff. The logs cannot establish customer resolution or answer accuracy.

Phase 0 made **zero new generative model calls**. The measurements come from the existing local commerce log. No prompts, transcripts, account identifiers or model outputs were copied into this report.

## Where 1.27 comes from

Count each [model adapter](../ecommerce/backend/src/ecommerce_api/ai/model.py#L109) event named `gemini.request_started` for the same request as a completed, unblocked [AI turn](../ecommerce/backend/src/ecommerce_api/ai/service.py#L31). The three paths below account for every one of those turns.

| Operations in execution order | Turns | Calls per turn | Total calls | Median turn |
|---|---:|---:|---:|---:|
| Analysis | 28 | 1 | 28 | 1.95 s |
| Analysis → GroundedAnswer | 8 | 2 | 16 | 4.99 s |
| ConversationSummary → Analysis → GroundedAnswer | 1 | 3 | 3 | 19.23 s |
| **Completed, unblocked** | **37** | | **47** | **2.39 s** |

The numerator is 37 plans, 9 grounded answers and 1 summary. **47 ÷ 37 = 1.2703**. All 47 used Gemini 3.5 Flash Lite. A provider SDK can retry within one adapter invocation. This metric counts application calls, so it cannot establish billable network attempts.

## Outcome and cost indicators

| Turn cohort | Turns | Calls | Input tokens | Output tokens | Median | Mean | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Completed without error code | 37 | 47 | 63,370 | 4,535 | 2.39 s | 19.34 s | 165.62 s |
| Failed | 5 | 9 | 10,822 | 1,009 | 18.27 s | 25.34 s | 49.02 s |
| Blocked by local guard | 1 | 0 | 0 | 0 | 0.11 s | 0.11 s | — |
| **All turns with an end event** | **43** | **56** | **74,192** | **5,544** | **3.37 s** | **19.59 s** | **121.27 s** |

Including failures and the refusal gives **56 ÷ 43 = 1.30** calls per finished turn. Four runs failed output validation and one reported model unavailability. The unavailable run used Gemma 4 31B IT. The remaining 55 invocations used Gemini Flash Lite. The totals are recorded usage, which can be incomplete after failures.

The only zero-call turn in this sample was blocked. No completed, unblocked AI turn had zero generative calls. Direct Wait and Connect actions bypass this telemetry, so the log cannot establish a store-wide zero-call resolution rate.

## Where time was spent

| Tools recorded on completed, unblocked turns | Turns | Calls | Median turn |
|---|---:|---:|---:|
| No tool recorded | 13 | 13 | 1.84 s |
| Policy search | 14 | 23 | 4.55 s |
| Order lookup | 6 | 7 | 1.92 s |
| Order lookup and handoff | 2 | 2 | 1.85 s |
| Order lookup and ticket operation | 2 | 2 | 2.18 s |

These are whole-turn durations grouped by the recorded tool list. For example, 4.55 s includes planning and any answer generation around policy retrieval. Only one finished request has detailed tool timings. Its policy search took 1.15 s. There is too little evidence to estimate typical retrieval latency. The 13 turns without recorded tools cannot all be classified as greetings or eligible FAQs.

### Outliers and timing coverage

| Completed, unblocked cohort | Turns | Median | Mean | Slowest |
|---|---:|---:|---:|---:|
| November 2026 | 16 | 2.88 s | 35.57 s | 235.01 s |
| December 2026 | 21 | 2.37 s | 6.97 s | 45.81 s |

- The three slowest turns lasted 235.01 s, 165.62 s and 121.27 s on November 21. None has individual guard timings. Their cause is unresolved.
- Of the 37 completed, unblocked turns, 21 include guard timings. On two December turns, screening events totalled 43.85 s out of 45.81 s and 26.90 s out of 29.39 s. The current-message checks alone took 43.22 s and 26.90 s. The logs do not isolate model initialization from inference.
- P95 is the 36th sorted observation for 37 turns and the 41st for 43 turns. The change in rank explains why the combined cohort has a lower P95. These small, mixed development samples support diagnosis only. They cannot demonstrate an improvement across releases.

## Reproduce the historical calculation

1. Use the original `logs/ecommerce.log` snapshot. It contained 1,136,841 bytes with SHA-256 `c60335af2c5fb299226c0ddf6609a8dc9b5acfdc97f6dbb12f77b69eea388eb6`. The first and last end events were 2026-11-20 00:01:49 UTC and 2026-12-18 01:40:46 UTC. A growing or rotated local log may yield a different cohort.
2. Read JSON lines and select `ai.turn_completed`. Verify 43 unique request IDs, 43 unique run IDs and one matching `ai.turn_started` for each. Keep these 43 as the denominator for all finished outcomes. Two of 45 starts have no end event and are excluded from duration and outcome calculations.
3. Join model starts to those 43 requests by `request_id`. Count unique `call_id` values including summary calls. Of 57 starts in the file, 56 match. Among the matched starts, 55 have response events and 51 have validation events. Counting validated responses would understate attempted work.
4. Select `status = completed` with null `error_code` for the 37-turn comparison. Count `prompt_attack_blocked` separately even though the service marks the refusal completed. Sum input and output tokens once per end event, without adding provider usage a second time.
5. Use `duration_ms` on the turn end event, divide by 1,000 and round after aggregation. Compute the usual median and nearest-rank P95 at position ⌈0.95 × n⌉, counting from one. Timings cover the AI service turn. They exclude earlier gateway work and browser rendering.

## Offline verification

**95 passed, 5 skipped** in the existing [AI workflow](../ecommerce/backend/tests/test_ai_workflow.py), [memory](../ecommerce/backend/tests/test_memory.py) and [guardrail](../ecommerce/backend/tests/test_guardrails.py) suites. Python 3.13.13 ran pytest without the optional PostgreSQL or live Prompt Guard flags. One database case and four real detector cases were skipped. No live Gemini benchmark, database integration run or new evaluation dataset was used.

The workspace virtual environment initially resolved editable packages from a sibling checkout. For this run, the current workspace's commerce, support and shared guardrail source directories were placed first on the process import path. All three imports were verified to resolve inside this workspace. No environment files were changed.

## What to compare in V2

Keep separate counts for structured actions, local replies, security checks, agent turns, summaries, refusals and failures. Record both customer-visible elapsed time and component durations. Separate cold starts from warm runs. Compare like operations and report actual task outcomes alongside call counts. Existing offline tests can cover ticket eligibility, retries and handoff behaviour without provider usage.

V1 used only one invocation on 28 of 37 completed, unblocked turns. A dedicated security call plus an agent loop can raise that count on support requests. Measure how often local routing and self-service actually avoid calls before claiming overall savings.
