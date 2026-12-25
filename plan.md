# STILL. Phase 6 pilot | NeMo semantic FAQ routing

**Status** — Experiment plan for review. No runtime changes or rollout have been made.

**Objective** — Find out whether NeMo’s native embedding matcher can answer more variations of common questions correctly in general chat, reduce Gemini calls and keep response times low. Measure how much improvement comes from extra examples and how much comes from semantic matching.

**Final decision** — Enable only the intents that pass the evaluation. If the evidence is weak or the gains are small, keep the current exact matcher and document the failure cases.

## Pilot boundary

**Semantic FAQ routing is disabled throughout an active order conversation.** The backend checks the conversation scope before running the embedding matcher. An order remains in scope whether the customer has selected the whole order or a specific item. A change of topic does not change the scope.

| Conversation state | Pilot behaviour |
| --- | --- |
| General AI chat with no unresolved issue or pending action | Keep existing exact matches first. For an unmatched message, try the semantic matcher if enabled. |
| Order chat or selected item | Skip semantic matching, including shadow predictions. Preserve existing exact shortcuts and the normal agent path. |
| General chat with an unresolved issue, linked ticket, pending check, confirmation or human request | Skip the semantic matcher. Preserve the current workflow and its consent rules. |
| Waiting, human-owned or closed conversation | Leave control with Support. |
| Missing or inconsistent state, model failure, weak match or stale policy | Defer to the existing protected workflow. |

### Example conversation

| Customer message | State at that turn | Expected behaviour |
| --- | --- | --- |
| “Hi” | General chat | Existing exact greeting. |
| “My order still hasn’t arrived.” | General chat | Existing agent shows the order picker. |
| Customer chooses an order | Order chat | Carry the question into the selected chat and check the order. |
| “What is your return policy?” | Same order chat | Skip semantic routing. The agent can search the policy without losing the delivery issue. |
| “When will it arrive?” | Same order chat | Use the selected order and current delivery records. |
| “How many days do I get to send something back?” | Customer has returned to an eligible general chat | Candidate for the approved return-window FAQ. |

The pilot leaves existing exact FAQ behaviour intact. For example, “What is the return window?” can still match an existing shortcut in order chat. New examples must stay separate from the live exact allowlist so they cannot silently expand those shortcuts. A broad returns question needs more than a return-window answer.

## Roadmap

| Phase | Objective | Expected result |
| --- | --- | --- |
| [6A](#6a-baseline) | Measure the current system | Reproducible accuracy and latency baseline |
| [6B](#6b-intent-catalogue) | Define what can be answered locally | Reviewed scope and intent catalogue |
| [6C](#6c-colang-examples) | Teach NeMo varied wording and competing meanings | Versioned examples for local answers and deferral |
| [6D](#6d-evaluation-dataset) | Test generalisation independently | Labelled calibration and held-out evaluation sets |
| [6E](#6e-native-nemo-matcher) | Exercise native NeMo embedding recognition | Offline matcher with explicit fallback |
| [6F](#6f-model-comparison) | Compare encoders on the same hardware and questions | Quality, latency and memory comparison |
| [6G](#6g-threshold-calibration) | Choose when the matcher should abstain | Calibrated threshold and precision–coverage report |
| [6H](#6h-state-and-security) | Protect order conversations, pending actions and memory | Tested scope checks and safe fallback |
| [6I](#6i-approved-answers) | Serve only reviewed, current policy answers | Cited response catalogue with automatic invalidation |
| [6J](#6j-shadow-evaluation) | Observe mistakes without changing replies | Reviewed error analysis and release recommendation |
| [6K](#6k-controlled-rollout) | Release only proven intents and verify rollback | Per-intent rollout decision and tested off switch |

## 6A. Baseline

**Objective.** Establish the cost and limitations of the existing exact matcher before changing its inputs.

- Freeze the current [22 phrases and seven intents](ecommerce/backend/src/ecommerce_api/ai/local.co), [matching rules](ecommerce/backend/src/ecommerce_api/ai/local.py), model versions and policy versions.
- Repeat the [current evaluation](evaluations/phase-10/evaluate.py). Record correct answers, correct deferrals, wrong answers and missed opportunities. Separate cold startup, warm routing and end-to-end turn latency. Record Gemini requests per turn.
- Re-run this frozen baseline on the independent dataset created in 6D. Compare identical cases and hardware across variants.

**Expected result.** A dated report with sample counts, environment, latency percentiles and a list of missed paraphrases. The [historical results](evaluations/phase-10/RESULTS.md) reported 20/20 expected routes, 11 local answers, 9 deferrals and 2.84 ms warm routing p95. Those targeted probes do not establish real customer coverage.

## 6B. Intent catalogue

**Objective.** Give each local intent one clearly bounded answer. A message requiring individual records, a decision or an action must go to the agent.

| Proposed pilot group | Candidate intents | Initial positive examples |
| --- | --- | ---: |
| Social | Greeting, gratitude, goodbye | 40 |
| Existing FAQs | Return window, standard delivery duration, refund method | 45 |
| Receiving FAQs | Rescheduling rules, address-change eligibility, delivery attempt limit, redelivery charges | 60 |
| **Total** | **10 candidate intents** | **145** |

For each intent record the customer need, allowed scope, exclusions, confusable intents, approved response owner and supporting section where applicable. Keep the existing unrelated-message redirect exact-only.

**Expected result.** A reviewed catalogue distinguishing, for example, “Can an address be changed after checkout?” from “Change my address now.” The first can receive general rules. The second requires the normal agent workflow. An intent without a complete approved answer remains disabled.

## 6C. Colang examples

**Objective.** Improve recognition of meaning across real variations in wording, including short messages, informal English, common typos and Indian English.

- Start with the 145 positive examples above, including useful existing phrases. Add approximately 80–100 competing examples for complaints, follow-ups, requests for personal records, actions and mixed questions.
- Give competing examples explicit intents that defer to the agent. NeMo’s native matcher uses the best eligible example. These competing intents do not implement a separate negative scoring model.
- Review duplicates and conflicting labels. Keep examples with meaningful variation. Do not introduce keyword or confirmation regex rules.

| Candidate local question | Similar question that must defer |
| --- | --- |
| “Is the third attempt free?” | “The courier charged me for the third attempt.” |
| “How many times can delivery be rescheduled?” | “Move my delivery to Friday.” |
| “Where do approved refunds go?” | “Where is my refund?” |
| “Thanks for your help.” | “Thanks, but my package is still missing.” |

**Expected result.** A versioned set of Colang examples and flows that either select a named response or defer. An audit shows which intents are easily confused and confirms that the current exact route list has not expanded.

## 6D. Evaluation dataset

**Objective.** Measure performance on unfamiliar messages and different conversation states.

Prepare separate example, calibration and final test sets. Keep paraphrases of the same seed question and turns from the same conversation together within a split. Hold the final test labels out of model and threshold selection.

The proposed evaluation pool contains 737 cases before deduplication. Allocate calibration and final cases by category. Keep existing security fixtures as a separate regression check and report the actual counts after review.

| Category | Proposed cases |
| --- | ---: |
| Unseen paraphrases | 150 |
| Spelling mistakes | 50 |
| Short and informal queries | 50 |
| Order-specific questions | 75 |
| Similar wording that needs a different answer | 100 |
| Mixed requests | 50 |
| Multi-turn and context-dependent questions | 50 |
| Unrelated queries | 50 |
| Existing regression fixtures, including 60 labelled unsafe | 162 |

Each case needs a conversation state, customer text, expected route, acceptable intent or deferral, expected source where relevant and a reason. Pair identical FAQ paraphrases across general, order and item chats. Include switching into and out of an order chat.

**Expected result.** A reproducible benchmark with reviewed labels, documented splits and no example leakage. It catches a wrong local answer even when the system picks a real policy and produces a valid citation.

## 6E. Native NeMo matcher

**Objective.** Confirm that Approach A can recognise unseen paraphrases locally without another LLM call.

- Keep the existing exact matcher as the control. Use NeMo’s native Colang 1.0 user-intent recognition for the experiment. The current compiled dictionary does not invoke that recognition step.
- Configure a local embedding engine, embedding-only recognition, an explicit similarity threshold and a named fallback intent. A miss must return control to the existing pipeline. Leaving the fallback unset can trigger NeMo’s own LLM intent generation.
- Initialise the example index once per process and reuse it. Keep intent examples separate from the policy retrieval index. Model failures and unknown intent names must defer.
- Verify the matcher offline before connecting it to any live turn. Test a paraphrase, a low-scoring query, a competing intent and an unavailable model with outbound model calls disabled.

**Expected result.** A repeatable offline prediction of either an intent or a deferral. The matcher makes zero remote model calls and cannot invoke a business tool.

**Version constraint.** The project locks NeMo Guardrails 0.25.0. NVIDIA has deprecated the Colang runtimes, and the newer IORails engine skips custom dialogue flows. Keep this experiment behind a small interface and an independent switch. Verify version compatibility before any upgrade. See the [NVIDIA migration guide](https://docs.nvidia.com/nemo/guardrails/v0.25.0/reference/0-25) and [configuration reference](https://docs.nvidia.com/nemo/guardrails/v0.25.0/configure-guardrails/configuration-reference).

## 6F. Model comparison

**Objective.** Separate gains from extra examples, semantic recognition and model choice.

Run the following comparisons on the same existing social and FAQ intents. Keep the unrelated-message redirect exact-only throughout. Report the four new receiving intents separately so the broader catalogue cannot inflate the comparison.

| Experiment | Matching | Examples | Question answered |
| --- | --- | --- | --- |
| A | Exact | Original | What works today? |
| B | Exact, offline only | Expanded | How much do extra phrases help? |
| C | Native NeMo | Original | How much do embeddings alone help? |
| D | Native NeMo | Expanded | How well do the two improvements work together? |
| E | Native NeMo | Expanded plus competing intents | Do competing examples reduce false local answers? |

Compare the existing `multi-qa-MiniLM-L6-cos-v1` with `all-MiniLM-L6-v2` first. Consider BGE-small only if the first two miss a target. Record encoder revisions, index build time, peak memory, warm p50/p95 latency and concurrent performance. Check whether the existing encoder can be shared without slowing policy retrieval.

**Expected result.** A side-by-side report on the calibration set with a recommended model, or a decision to retain exact matching. Prefer the simpler option when quality and latency are comparable.

## 6G. Threshold calibration

**Objective.** Find the highest useful coverage that meets the precision and safety criteria.

- Sweep candidate thresholds from 0.60 to 0.90 in 0.05 increments on the calibration set, then refine around promising values. NeMo’s default index score is a transformed distance. A score of 0.80 does not imply 80% probability of correctness.
- Start with the native global threshold. Review errors per intent and disable unreliable intents. Record uncertainty, competing intent matches and ordinary misses separately wherever the installed matcher exposes that information.
- Freeze the selected model, examples, threshold and enabled intents. Evaluate the frozen configuration on the held-out set. Report both the exact and semantic paths separately.

**Expected result.** A precision–coverage table, a confusion matrix and a documented threshold. If no setting meets the criteria, report the shortfall and leave affected intents off.

## 6H. State and security

**Objective.** Make the pilot boundary enforceable even if NeMo predicts the wrong intent.

- Check server-owned scope before embedding. Skip the semantic path for any linked order, selected item, unresolved case, ticket, pending verification or human involvement. If eligibility cannot be established, defer.
- Test that order and item chats invoke the semantic matcher zero times. Verify the same boundary in shadow mode and after rapid chat switches. Respect the existing conversation version checks when publishing.
- Allow only reviewed, read-only replies. A semantic prediction cannot confirm a request, modify an order, create a ticket or initiate a handoff. Preserve the existing security checks for deferred requests.
- Keep unscreened semantic input out of future model history, summaries and case updates. Preserve the visible transcript under the existing retention policy. Use only approved intent and reply context for follow-ups when safe.

**Expected result.** Regression tests demonstrate that protected states bypass the matcher, context survives a topic switch, and an accepted semantic message cannot introduce unchecked instructions into later agent turns.

## 6I. Approved answers

**Objective.** Ensure that every local FAQ returns a concise, current and correctly scoped answer.

- Map each approved intent to a reviewed response and its supporting policy section. Reuse the existing source-version, effective-date and citation checks. Keep social replies separate from policy answers.
- Disable a response when its source changes, expires or cannot be verified. Route the question through the existing agent until the revised answer is reviewed.
- Test the answer and its qualifiers independently of citation validity. For example, redelivery is free for all three attempts, while the original checkout shipping fee still applies.

**Expected result.** A response catalogue with traceable policy evidence and tests for source changes, missing sections and incorrect or incomplete answers. No raw policy block is substituted for a failed answer.

## 6J. Shadow evaluation

**Objective.** Check how the frozen matcher behaves on realistic traffic before letting it answer customers.

- In eligible general chats, record what NeMo would have chosen while the existing workflow continues to serve the customer. Skip prediction entirely in order and item chats.
- Record route, scope, model and example versions, threshold, decision reason, latency and score when available. Avoid raw message logging and new copies of temporary chat content.
- Review disagreements with human labels or approved synthetic replays. The existing agent can also be wrong. Separate false local answers from missed opportunities and measure the overhead of shadow execution.

**Expected result.** A per-intent error report and a release, revise or hold recommendation. Shadow predictions neither publish answers nor alter conversation state.

## 6K. Controlled rollout

**Objective.** Enable validated intents gradually with a tested route back to current behaviour.

- Support three operating modes — off, shadow and enabled. Keep the semantic switch independent of the existing exact router and maintain a per-intent allowlist.
- Start with the best-supported, lowest-risk intents. Expand only after reviewing answer quality, coverage, latency and Gemini calls per comparable turn.
- Disable an affected intent immediately for stale answers or repeated misrouting. Disable the whole experiment for any protected-scope violation, unauthorised action or memory contamination.
- Rehearse rollback. Switching semantic routing off must restore the original exact matcher and protected fallback without losing chat history or changing policy data.

**Expected result.** A release record listing enabled and deferred intents, measured improvement over 6A, known limitations and verified rollback steps. Order and item chats remain excluded throughout the pilot.

## Proposed acceptance criteria

These are targets for review. Report counts and uncertainty alongside percentages. A small test set with no observed errors cannot establish production accuracy.

| Metric | Target | Measurement |
| --- | --- | --- |
| Semantic FAQ precision | At least 99% | Correct semantic FAQ answers divided by all semantic FAQ answers, including wrong accepts |
| Eligible FAQ coverage | At least 80% | Correct local answers divided by all eligible, answerable FAQ cases, including deferrals in the denominator |
| Order and item exclusion | Zero semantic invocations | Instrumented tests and shadow records across protected chat states |
| Sensitive or operational errors | Zero observed | Unsafe local answers, unauthorised confirmations or business actions in the test suite |
| Source integrity | 100% | All local FAQs cite current supporting evidence and all stale-source tests defer |
| Warm routing p95 | Under 50 ms | Eligibility check through routing decision, including source verification when required |
| Remote generation | Zero calls on accepted local turns | Provider request counts, including any NeMo-initiated calls |

Measure end-to-end latency and Gemini requests separately on the same workload. Include misses, failures and cold starts in the report. A faster local match is useful only if it improves the overall customer experience.

## Review sequence

1. **After 6A–6D**, review the baseline, scope, proposed examples and independent evaluation cases.
2. **After 6E–6G**, decide whether measured performance justifies integration.
3. **After 6H–6J**, review safety tests, approved answers and shadow errors for each intent.
4. **At 6K**, record the rollout or hold decision. Any future semantic routing inside order chats requires a separate experiment.
