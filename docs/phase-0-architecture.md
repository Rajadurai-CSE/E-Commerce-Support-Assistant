# Still V2 · Phase 0 · Current architecture

**Start here.** The current assistant makes a single plan before it sees the order or policy evidence. Python then decides which actions to take. The first migration step is to extract the decisions shared by chat and self-service while keeping V1 available for comparison.

The [business rule inventory](phase-0-business-rules.md) distinguishes existing behaviour from agreed changes. The [performance baseline](phase-0-performance.md) reports historical measurements and offline checks. Phase 0 changes documentation only.

## How a V1 message travels

```mermaid
flowchart TD
    UI[Chat text or starter prompt] --> R[Commerce gateway]
    R --> S[Save redacted message in Support]
    S -->|Human mode or answered replay| Done[Return conversation]
    S -->|New AI turn| G[Local Prompt Guard 2 22M]
    G -->|Blocked| P[Publish fixed or validated reply]
    G -->|Allowed| M[Load checkpoint and prepare memory]
    M --> A[analyze • Analysis call]
    A -->|Conversation| K[remember]
    A -->|Support| B[gather]
    B --> C[act]
    C --> D[respond • conditional GroundedAnswer call]
    D --> K
    K -->|Reply| P
    K -->|Handoff| Done
    P --> Done
    UI2[Wait or Connect selection] --> Choice[Support choice endpoint]
    Choice --> Done
```

Only **analyze, gather, act, respond and remember** are LangGraph nodes today. The gateway, guard, memory preparation and publication surround the graph. The [graph definition](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L477) and [turn service](../ecommerce/backend/src/ecommerce_api/ai/service.py#L31) establish the runtime behaviour. The earlier [security planner experiment](guardrail-architecture-decision.md) evaluated a different contract.

### Before the graph

1. [Chat starter buttons](../ecommerce/frontend/chat.js#L74) submit ordinary text. The [Wait and Connect handler](../ecommerce/frontend/chat.js#L204) already submits a structured choice. Starting chat from an order can supply the selected order.
2. The [gateway](../ecommerce/backend/src/ecommerce_api/ai/routes.py#L88) verifies the selected demo customer, obtains a per-conversation transaction lock and asks Support to save a payment-redacted message. Support owns the transcript. A replay with an existing reply skips execution. A previously recorded AI run also prevents duplicate processing.
3. The [guard](../ecommerce/backend/src/ecommerce_api/ai/guardrails.py#L163) checks the current message before checkpoint access. A blocked message receives a fixed refusal. An unavailable guard stops processing. Both cases avoid business tools.
4. [Memory preparation](../ecommerce/backend/src/ecommerce_api/ai/memory.py#L75) screens history and summaries, retains recent messages within a token budget and can make up to four summary calls on overflow. Customer and order scope govern memory reuse. A support lifecycle change clears unfinished checks and structured claims. Current order and passage evidence starts empty on each turn.

### Inside the graph

| Node | Current responsibility | Generative call |
|---|---|---|
| [analyze](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L67) | Produces a validated plan with route, issue, proposed tools, entities and workflow flags. A social reply skips straight to memory. | One Analysis |
| [gather](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L104) | Resolves the customer's order, asks for clarification if necessary and retrieves screened policy evidence. | None |
| [act](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L240) | Interprets case state, validates delays, handles missing items, creates or reuses tickets, offers choices and initiates handoffs. Can supply the final wording. | None |
| [respond](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L391) | Skips generation after handoff or a prepared answer. Falls back when evidence is absent. Otherwise validates support flags and citation IDs. | Zero or one GroundedAnswer |
| [remember](../ecommerce/backend/src/ecommerce_api/ai/memory.py#L211) | Updates case claims and provenance using the plan and current support state. Social turns preserve pending work. | None |

Every node update is sanitized before checkpointing. After the graph, the service redacts the answer again, checks the current conversation version through Support and records tool steps, usage and outcome. A successful handoff suppresses further AI publication. A conflicting conversation update supersedes a late reply.

## Dependencies and migration boundaries

| Component | What to reuse | What to change later |
|---|---|---|
| [Model adapter](../ecommerce/backend/src/ecommerce_api/ai/model.py#L104) | Token limits, structured validation, usage records and safe failure categories. | Retire the large Analysis plan after parity checks. Give Gemini Flash Lite separate security and agent contracts. Only the agent gets tools. |
| [Commerce records](../ecommerce/backend/src/ecommerce_api/commerce/service.py#L65) | Owned order lookup, shipment deadlines, refund states and overdue flags. | Move order resolution and relevant issue assessment out of gather and act. A generic read must stay free of ticket writes. |
| [Assistant tools](../ecommerce/backend/src/ecommerce_api/ai/tools.py#L120) | Sanitized evidence, operation keys and precondition checks. | Return verified results, completed operations, permitted actions and guidance from trusted services. Keep ordinary reads available. Gate handoff by current eligibility. |
| [Policy retrieval](../ecommerce/backend/src/ecommerce_api/knowledge/service.py#L306) | Current-document filtering, BM25 and dense search, fusion, reranking, relevance filtering and up to three passages. | Expose retrieval to the agent. Keep citations and passage screening. Invalidate approved FAQs when their sources change. |
| [Support service](../support/backend/src/support_api/service.py#L503) | Ticket records, deadline timestamps, replay protection, notifications, operator queue and live chat. | Evaluate eligibility consistently for free text, buttons and direct API requests. Keep ticket creation separate from handoff. |
| [Checkpoint and turn preparation](../ecommerce/backend/src/ecommerce_api/ai/service.py#L234) | Thread isolation, durable case state and bounded history. | Look up lightweight state before local routing. Prepare full memory only after security approval. Remove the dependency on plan fields in remember_case. |
| [Configuration defaults](../ecommerce/backend/src/ecommerce_api/config.py#L38) | Gemini Flash Lite, local MiniLM retrieval models and PostgreSQL. | Validate replacement screening for history, summaries and retrieved content before retiring the existing local guard. |

## Agreed V2 direction

Structured actions call shared services directly. Free text follows **Router → Security → Agent ⇄ Tools → Finalize**. NeMo may finish high-confidence social, approved FAQ and off-topic turns locally. Uncertain or context-dependent messages continue to security. Fixed responses never grant tool access. The agent can request additional evidence after seeing results. The backend enforces required operations, even if the agent omits them.

The first extraction should separate three responsibilities currently interleaved in [act](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L240).

1. **Assess** the relevant item, shipment or refund from scoped records without writing anything.
2. **Apply** required case operations once for a verified support purpose. Return the actual outcome and deadline.
3. **Present** the outcome through the agent or structured UI. Derive any escalation offer from the same backend decision.

Phase 1 can preserve V1 presentation while extracting these responsibilities. Phase 2 changes the waiting and escalation policy. Keeping those changes separate makes a regression easier to locate.
