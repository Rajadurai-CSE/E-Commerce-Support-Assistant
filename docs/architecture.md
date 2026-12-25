# Still — Architecture and module ownership

This document records the original implementation. For the current assistant, see [Phases 6–10](phases-6-10.md), [tool contracts](phase-3-agent-tools.md) and [ticket and escalation rules](phase-2-ticket-escalation.md).

Status: Phase 1 architecture implemented: two frontends/backends, PostgreSQL commerce/support schemas, dummy checkout, simple policy RAG, LangGraph, and human support workflows. Final integration results are recorded in [MODULES.md](../MODULES.md). Dedicated role provisioning was declined; current local credentials are preserved. Earlier module review gates are superseded by authorization to finish Phase 1.

Read this with [the product brief](../product.md) and [the proposed data schema](data-schema.md).

For the request flow, implemented stack, and backend integration, see [backend overview](backend-overview.md). See [README](../README.md) for current commands and [API contracts](api-contracts.md) for exact interfaces.

## 1. Decisions and assumptions

Confirmed:

- Two separately runnable projects in one repository: e-commerce and human support.
- The customer stays on the e-commerce website for the embedded AI chat, human chat, ticket tracking, and notifications.
- Each project has a Python/FastAPI backend and owns its PostgreSQL schema. Communication crosses project boundaries through APIs, not direct table access.
- The e-commerce backend owns AI orchestration, retrieval, and model integration. The support backend owns shared conversations, tickets, human replies, and notifications.
- The support page is public for the Still demo: no support user ID/password, one seeded default support identity, and all tickets visible.
- Tickets are picked manually from the queue. There is no automatic assignment or multi-agent routing.
- Only one live human conversation can be active in the demo at a time. Reviewing/updating other tickets does not reserve a live slot.
- Customer message submission is disabled while awaiting human support; status and history remain visible.
- After a short waiting timeout, retain the case for asynchronous follow-up and show that live support is unavailable. Notify inside the e-commerce website when review starts or an agent replies.
- The support operator can investigate and post updates or resolve a case while the customer is offline.
- Commerce data includes product reviews for Phase 2, seller rating summaries, and sample saved addresses and dummy payment methods. Checkout snapshots the selected address and payment display values on each order.
- LangChain model integration and LangGraph orchestration.
- Local Windows PostgreSQL is selected for initial development, with Supabase as the later hosting target. See [local setup](local-postgres.md).
- One order and one issue per conversation. The order can be unknown while the assistant asks clarifying questions. A new issue or different order starts a new conversation.
- Agents can resolve tickets; a follow-up about the same unresolved problem reopens the existing ticket.
- Ticket creation is automatic for a missed delivery/refund promise.
- Human handoff and notifications happen within the software.

Implemented technical choices:

- One local PostgreSQL instance, separately owned `commerce`/`support` schemas and migration histories. No new database roles were provisioned.
- Versioned policy retrieval through BM25 + CPU FAISS, reciprocal rank fusion and MiniLM reranking. PostgreSQL holds bounded chunks, citation lineage and embedding arrays; no pgvector extension is required. See [retrieval details](retrieval.md).
- Configurable Google-hosted `gemini-3.5-flash-lite` through LangChain; a live planner invocation is verified. LangGraph dispatches a validated JSON plan through application code, not provider-native function calls.
- Polling for saved conversations, support queues, and notifications, with no model call on reads.
- Server-owned 180-second default live-wait timeout, configurable through `SUPPORT_LIVE_WAIT_SECONDS`.
- Commerce-owned PostgreSQL LangGraph checkpoints, separate from support-owned public message history.

## 2. Model decision

The configurable default is `gemini-3.5-flash-lite` through `ChatGoogleGenerativeAI`. A real planner request succeeded. Gemma and Gemini are different model families; this uses Google's hosted API with the Gemma model ID.

The adapter requests a JSON plan or grounded answer and validates it with Pydantic. Analysis uses the message, history, selected order, linked-ticket status, escalation choice, and pending checks to choose a conversation or support route. A conversation plan contains a short social reply and cannot contain tool requests or support-operation fields; it ends the graph immediately without changing case context or clearing pending work. There is no fixed greeting phrase matcher. A substantive or mixed social/support message follows analyze → evidence → support rules → answer. Policy and order facts require verified evidence; social replies do not require documents or citations. Backend dispatch executes the four permitted tools, enforcing ownership, state, deadlines, and action prerequisites. An acknowledgement alone is not consent to hand off or confirm troubleshooting. Native provider tool declarations are not required or claimed. Account quotas can prevent any AI reply, including greetings; failures remain visible and offer human support.

Changing the model setting does not change ticket logic, schemas, or frontends. No embedding model is used in this lexical first version.

References checked November 7, 2026:

- [Hosted Gemma models and function calling](https://ai.google.dev/gemma/docs/core/gemma_on_gemini_api)
- [Gemma 4 function calling](https://ai.google.dev/gemma/docs/capabilities/text/function-calling-gemma4)
- [LangChain Google integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai)

## 3. High-level architecture

```mermaid
flowchart LR
    Customer[E-commerce website with embedded chat] --> API[E-commerce FastAPI backend]
    Agent[Public support workspace] --> Support[Support FastAPI backend]
    API --> Commerce[Commerce module]
    API --> AI[AI workflow]
    API -->|Conversation and ticket APIs| Support
    AI --> Tools[Four validated tools]
    Tools --> Commerce
    Tools -->|Create ticket and request human APIs| Support
    Tools --> Retrieval[Policy retrieval]
    AI --> Model[Configurable chat model]
    Commerce --> DB[(Commerce PostgreSQL schema)]
    Support --> SupportDB[(Support PostgreSQL schema)]
    Retrieval --> Policies[(PostgreSQL full-text policy tables)]
    AI --> Checkpoints[(LangGraph checkpoints)]
```

Both owned schemas, policy tables, and checkpoints share the local PostgreSQL instance. The e-commerce backend relays support messages/notifications into its embedded chat. Customers are never redirected to support. The public demo operator page does not imply production authentication or database-role isolation.

## 4. Logical modules

| Module | Responsibility | Owns | Does not own |
| --- | --- | --- | --- |
| Platform and contracts | Per-project configuration/database access, API contracts, errors, integration conventions | Documented cross-project contracts and infrastructure conventions | Cross-project direct database writes |
| Commerce | Demo customers, saved sample addresses/payment methods, catalog, reviews, seller ratings, dummy orders, shipments, refunds | Commerce source records, checkout snapshots, and read APIs | Phase 2 recommendation workflows, AI refunds, or real payment execution |
| Support operations | Cases, history, manual picks, one live session, shared messages, notifications, waiting timeout | Support project and durable support state | AI orchestration or commerce tables |
| Knowledge retrieval | Policy versions, bounded section/table chunks, BM25/FAISS and reranking, citations | E-commerce policy and embedding tables | Live order/support facts |
| AI orchestration | Intent interpretation, contextual checks, tool selection, response generation, run traces | E-commerce project LangGraph workflow, checkpoints, prompts, tool adapters | Support tables or operator actions |
| Customer application | Product/order screens, chat, ticket history, notifications | Customer-facing HTML/CSS/JS | Backend rule enforcement |
| Agent application | Public ticket queue, pick/review, start/end live chat, reply/resolve workflow | Support-project HTML/CSS/JS with default operator | Login, automatic assignment, or multi-agent management |
| Evaluation | Seeded support scenarios, contract checks, integration verification | Reproducible expected outcomes and reports | Runtime business state |

## 5. Implemented repository layout

```text
product.md
docs/
  architecture.md
  data-schema.md
  api-contracts.md         implemented cross-project request/response agreement
ecommerce/
  backend/
    src/ecommerce_api/
      main.py
      config.py
      database.py
      commerce/
      ai/                 graph, state, prompts, tools, model adapter
      knowledge/
      support_client.py   support API integration; no support table access
    migrations/           commerce-owned schema and AI/retrieval tables
    tests/
  frontend/               storefront, embedded AI/human chat, tickets, notifications
  data/
    policies/
support/
  backend/
    src/support_api/
      main.py
      models.py
      service.py          tickets, conversations, handoffs, notifications
      commerce_client.py  validates customer/order context through API
    migrations/           support-owned schema only
    tests/
  frontend/               public operator workspace; no customer support site
scripts/                  explicit setup and two-server launcher
```

## 6. Implementation ownership

Agent here means a development agent, separate from a human customer support agent. Four work packages fit four implementation owners. They can be reassigned without changing the module boundaries.

| Work package | Primary ownership | Expected handover | Dependencies |
| --- | --- | --- | --- |
| A: commerce and integration foundation | E-commerce backend core/commerce, commerce migrations, commerce seeds, API-contract coordination | Commerce API, dummy checkout profiles, review seeds, seller ratings, and project startup conventions | Reviewed schema |
| B: support backend | Support backend, its migrations, tests, and default-operator seed | Ticket lifecycle, messages, manual picks, wait timeout, one live slot, asynchronous updates, notifications | A's external reference contract |
| C: AI and retrieval | E-commerce AI/knowledge modules, support client, policy data, evaluation scenarios | Four-tool workflow, model adapter, policy retrieval, AI integration | A/B API contracts; can begin with fixtures |
| D: both frontends | E-commerce frontend and support frontend | Embedded customer experience and public support console | Each project's API contract; can begin with fixtures |

Each package supplies its own relevant tests. A coordinator reviews cross-project contracts and end-to-end integration. A integrates C's commerce-schema migrations; B owns support migrations. Each project owns its own backend entry point and dependencies. No agent edits another owner's files without agreement.

Integration sequence used:

1. Review schema and API/service contracts.
2. Establish shared types, database conventions, and representative fixtures.
3. Work on B, C, and D in parallel; A completes commerce and integrates commerce/AI migrations.
4. Integrate one vertical scenario: late delivery → ticket → human queue → agent reply → customer notification.
5. Add the remaining scenarios and measure routing correctness and latency.

## 7. Four tool contracts

Customer identity comes from the trusted request context. A model cannot choose another customer ID.

Saved payment profiles support dummy checkout, not the AI tools. Keep profile data out of model context by default; read refund status from refund records. Phase 2 will use the new product-review source data while Phase 1 keeps its four support tools.

| Tool | Input | Output | Backend rules |
| --- | --- | --- | --- |
| View order details | Optional selected order ID; server may return the customer's order choices when selection is missing | Order, items, shipments/events, refunds, related ticket summaries from the support API, verified deadlines, snapshot time | Ownership check; read-only; ambiguity produces choices, not an arbitrary order |
| Fetch documents | Query, policy topic, optional seller/product context | Relevant passages with document version, chunk ID, title, and reference | Filter applicable policies; no unsupported answer if evidence is absent |
| Create support ticket | Conversation reference, issue type, selected subject, description, stable operation key | Ticket ID/number, status, whether created/reused/reopened, actual response deadline | Validate scope and missed-promise eligibility where applicable; deduplicate transactionally |
| Connect to human | Conversation reference, reason, stable operation key | Confirmation ID, then handoff ID and waiting deadline | Confirm and queue a live conversation. An existing ticket link is optional. |

The model can propose a summary. Original messages and tool facts remain available so a human does not depend solely on that summary.

## 8. Shared interface contracts

Each backend uses `/api/v1`; exact implemented paths/payloads are in [api-contracts.md](api-contracts.md). Customer operations are exposed through e-commerce; support owns persisted conversation/case results. Internal APIs validate external references without invoking the model or recursively calling support.

| Area | Operations | Minimum information returned |
| --- | --- | --- |
| Demo identity | Select a seeded customer; use the default support identity automatically | Customer context or default operator display name; no support sign-in |
| Commerce | List products/reviews/seller ratings; list own sample addresses and dummy payment profiles; create/read dummy orders | Structured product attributes, source reviews, seller rating/count, display-only payment profiles, checkout snapshots, shipments, refunds |
| Conversations | Create/list/read; submit message; poll complete small-demo history | Conversation ID, scope, mode, ordered messages, ticket, can_send_message, waiting deadline, permitted UI actions |
| Tickets | List/read own cases | Ticket number, status, customer-visible updates, factual response deadline |
| Support choice | Submit confirmation, live queue or ticket choice | Persisted choice and resulting handoff state; validates the offered action |
| Agent workspace | List all tickets; pick for review; start/end one live conversation; post update; resolve | Default operator claim, conversation context, lifecycle, latest record version; no login or auto-assignment |
| Notifications | List and mark read | Type, customer-safe text, target conversation/ticket, read timestamp |

Shared conventions:

- UUID identifiers, ISO 8601 UTC timestamps, money in integer minor units plus currency.
- Conversation reads return the full ordered history for this small demo; notifications expose ordered sequences and a next cursor.
- Persist customer messages before model invocation. A synchronous turn returns the saved result or a truthful provider failure; stable message IDs make retries safe.
- Mutating requests carry a stable request key. Conversation messages have a unique client message ID; ticket/handoff retries reuse the original business operation key.
- API errors use `detail: {code, message}`; validation may return FastAPI's normal error list. Distinguish missing records, invalid choices, assignment conflict, and temporary service failure. AI run records retain safe provider error categories.
- A duplicate claim or attempt to start a second live conversation returns a conflict response. Multiple browser tabs still share the one default operator and one live slot.
- Support rejects customer message writes while waiting or in asynchronous follow-up, even if a caller bypasses the disabled composer. Read polling and notifications continue.
- Frontends render only server-provided allowed actions. Free text can also express the same choice.
- Server checks conversation ownership before publishing an AI response or support mutation. A late model result cannot post after a human has taken ownership.

## 9. Support state and workflow

Conversation mode: **AI → Waiting for human → Human or Follow-up → Closed**. When the live waiting period expires, follow_up allows a customer to keep waiting, cancel or switch to a ticket. Customer text submission is enabled only in ai and human modes. History, ticket tracking, and notifications remain readable in every mode.

Ticket lifecycle: **Open → In review → Resolved**. Only an agent starting review changes a ticket to In review. Reopening changes Resolved to Open and records the reason. A delay alone never implies that a ticket has been reviewed.

Handoff lifecycle: **Queued → Assigned → Completed**, with Cancelled available when closed before handling. Requests remain queued after the live-wait timeout; they are not deleted or turned into duplicate tickets. There is one default operator and at most one assigned live handoff globally.

Live-wait timeout: begin from server-stored queued_at and wait_expires_at, three minutes apart by default. If no manual live claim occurs before expiry, change waiting_for_human to follow_up and add one factual system update. Keep input disabled and retain the case. Support evaluates/persists expiry on reads/actions, independently of a browser timer; a closed browser sees the expired state on its next read. No background sweep is required in Phase 1.

Manual review and live chat are separate actions. Picking a ticket starts In review and can notify the customer without occupying the live slot. Starting live chat manually assigns that slot, switches the same embedded conversation to human, enables customer messages, and sends an in-app notification. An operator can instead investigate and post public ticket updates asynchronously. Ending a live session for investigation releases the slot and moves the conversation to follow_up while the ticket stays open/in_review. Resolving closes its pending handoff/conversation and notifies the customer.

The graph records issue classification, selected scope, completed checks, verified deadlines, whether the wait/connect choice was offered, and the customer's selection. Durable business facts come from PostgreSQL; checkpoints store workflow progress. The assistant must reload current ticket, choice, and assignment state before acting rather than trusting an old checkpoint.

Once a customer selects human support, AI business actions and generated replies stop. Only system status updates and operator updates continue until a human enables live chat. A customer may close the widget or leave the site; returning restores the server state without restarting the timeout. A different conversation for the same pending case must return the existing pending conversation, not bypass its input lock. A later follow-up on a resolved case can reopen its ticket and begin a fresh AI interaction; history is retained. A different order/issue gets a new conversation.

## 10. Integration criteria

- The customer stays on the e-commerce site throughout AI support, waiting, human chat, and ticket tracking.
- Project communication uses APIs and external references; neither project reads the other's tables.
- Every commerce/support query uses the selected customer scope.
- Retry and concurrent execution produce one matching ticket/handoff, not duplicates.
- Agent assignment and AI response publication cannot race into contradictory ownership.
- Ticket and conversation updates create in-app notifications in the same durable operation. Polling reads these stored notifications; external delivery infrastructure is unnecessary.
- A notification is an update indicator; it does not replace the stored message or ticket event.
- Cross-project AI output publication is idempotent: support validates the expected conversation version/mode and stores the message, then e-commerce records the acknowledgement in ai_runs. Retrying an uncertain network response returns the original message rather than posting another. There is no transaction spanning both project schemas.
- Verify refresh/revisit during waiting, timeout while the widget is closed, a claim near expiry, one-live-session capacity, asynchronous offline updates, and manual resolution.
- Evaluation checks actual tools and resulting state, not only whether the answer sounds helpful.

## 11. Handover and future decisions

The complete local demo includes checkout and seeded scenarios, five Still policy sources, configurable Gemini integration, hybrid BM25/FAISS retrieval, and a 180-second default waiting deadline. Final verification is in [MODULES.md](../MODULES.md).

Later work may evaluate retrieval relevance calibration, product understanding, hosting/data transfer, production authentication/roles, and background workers. Model quotas remain an account-level operational constraint; no unlimited free tier is assumed.
