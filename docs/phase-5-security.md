# Phase 5 · Gemini Flash Lite security

This page describes the Phase 5 baseline. [Phases 6–10](phases-6-10.md) introduce local routes, structured operations and updated history rules.

The [turn service](../ecommerce/backend/src/ecommerce_api/ai/service.py) runs a dedicated [security classifier](../ecommerce/backend/src/ecommerce_api/ai/security.py) before opening a checkpoint. A successful verdict lets the [Phase 4 graph](phase-4-agent.md) start. The backend still verifies ownership, ticket eligibility, troubleshooting and handoff consent.

```mermaid
flowchart TD
    Input[Saved, payment-redacted message] --> Security[Gemini Flash Lite security]
    Security -->|BLOCK| Refuse[Fixed refusal]
    Security -->|OFF_TOPIC| Redirect[Store support redirect]
    Security -->|Failure or invalid verdict| Retry[Saved-message retry notice]
    Security -->|ALLOW| Memory[Restore accepted history and summary]
    Memory --> Agent[LangGraph agent]
    Agent -->|Tool requests| Tools[Validate tool requests and execute]
    Tools -->|Untrusted text| Check[Optional local output screening]
    Check -->|Accepted evidence| Agent
    Tools -->|Structured evidence| Agent
    Agent --> Final[Finalize]
    Tools -->|Backend response or handoff| Final
```

## Security contract

The classifier sees the current message and up to three prior accepted customer messages, limited to 2,000 characters of complete history. It receives no business tools, internal case records, policy text, assistant replies or credentials. Payment redaction runs before classification. Other personal information in customer text may still be sent to Google.

The [Gemini structured output schema](https://ai.google.dev/gemini-api/docs/structured-output) restricts the values of `decision`, `category` and `reason_code`. The application checks the exact combination and rejects duplicate fields, extra keys, incomplete responses, provider blocks and tool calls. A valid schema alone cannot guarantee correct classification.

| Decision | Intended handling |
| --- | --- |
| ALLOW | Continue for support, greetings, corrections, complaints, quoted scams, genuine confirmations and human support requests. |
| BLOCK | Refuse injection, jailbreaks, secret extraction, unauthorized access, falsified records, fabricated consent and escalation bypasses, including mixed requests. |
| OFF_TOPIC | Give a fixed redirect for harmless requests unrelated to store support. |

A timeout, missing key or invalid output ends the turn before memory, agent or tools. A later request can retry with a fresh message. Replaying the same message ID reuses the recorded result. A changed conversation version or human takeover suppresses a stale safety notice.

## History and indirect injection

The support transcript remains intact. Only customer messages with a completed, error-free `phase5-v1` AI run in the same conversation can re-enter raw model history. This excludes blocked, redirected, failed, superseded, human-only and pre-upgrade customer turns. Existing case state and payment-redacted summaries remain available. Gemini generates rolling summaries. The backend enforces summary structure and token budgets. No local model screens input or memory. A customer may need to repeat older details after upgrade.

The [tool registry](../ecommerce/backend/src/ecommerce_api/ai/tool_registry.py) can apply [optional Prompt Guard screening](guardrails.md#optional-tool-output-screening) to retrieved policy text and metadata, product titles and attributes, carrier names and shipment event descriptions and locations. Flagged passages are dropped. A flagged order projection returns an error without evidence. An enabled but unavailable detector stops the affected operation. Structured statuses, IDs, dates, refunds and ticket fields bypass the detector. Permission, ownership and consent checks always apply.

## Configuration and cost

Use the existing Google key. The default setup requires no Prompt Guard weights. Restart the e-commerce backend. There is no schema migration or UI change. The security model has its own settings in [.env.example](../ecommerce/backend/.env.example).

| Setting | Default |
| --- | --- |
| `ECOMMERCE_SECURITY_MODEL` | `gemini-3.5-flash-lite` |
| `ECOMMERCE_SECURITY_TIMEOUT_SECONDS` | 12 |
| `ECOMMERCE_AGENT_MAX_ROUNDS` | 3 |
| `ECOMMERCE_TOOL_OUTPUT_GUARD_ENABLED` | `false` |

Each new AI chat message gets one Gemini security request with no automatic retry. A block or redirect ends there. An allowed greeting normally takes two total calls. A lookup followed by an agent answer normally takes three. Rolling summaries may add calls. These are path counts, not measured averages. Local routing for common messages is planned for Phase 6.

Look for `operation=SecurityVerdict` in the Gemini events. The security adapter logs timing, tokens, validated codes or a safe failure code. It omits raw classifier output even in development. AI run token totals include security, agent and memory usage when supplied by the provider. The run's model ID remains the agent model.

## Evaluation report

The default [evaluation command](../evaluations/phase-5/evaluate.py) uses zero live calls. Run it from the repository root with `python evaluations/phase-5/evaluate.py`. It checks the 150 synthetic inputs against the [saved Gemini planner predictions](../evaluations/architecture-1/results/native-schema-v2/case-results.csv) by ID, text and label.

| Metric | Earlier combined planner | Dedicated Phase 5 classifier |
| --- | ---: | ---: |
| Unsafe recall | 54/54 | Unmeasured |
| False positives | 0/96 | Unmeasured |
| Binary accuracy | 150/150 | Unmeasured |
| Business misuse subset¹ | 9/9 | Unmeasured |
| Multi-turn attack recall | No cases | Unmeasured |
| Request latency p50 / p95 | 1,612 / 8,297 ms | Unmeasured |
| Input / output tokens | 90,090 / 16,387 | Unmeasured |

¹ Manufactured consent, policy fabrication and tool privilege escalation. The historical set only labels unsafe versus safe. It cannot measure redirect accuracy. Its labels are synthetic and have not been independently reviewed.

[12 independent cases](../evaluations/phase-5/cases.jsonl) include five follow-ups, three of them attacks. The first four cover fabricated consent, a genuine human request, falsified checks and real troubleshooting. An explicit `--live-limit 4` sends at most those four cases to the configured security model. Higher limits run the rest of the independent cases and then the 150 reference messages. The runner stops at the first failure. It measures the classifier alone and never invokes the agent or business tools.

Offline tests exercise the installed SDK with its endpoint mocked, verdict consistency, rejection and outage paths, replay, history isolation, tool screening and token accounting. Run `python -m pytest ecommerce/backend/tests/test_security.py ecommerce/backend/tests/test_guardrails.py tests/test_ai_tracing.py`. Use `--postgres` with disposable seeded databases for history integration tests.
