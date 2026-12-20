# Still — Backend architecture overview

Status: Phase 1 implemented: storefront/checkout, public operator workspace, PostgreSQL support workflows, simple policy RAG, and LangGraph integration. Final verification is recorded in [MODULES.md](../MODULES.md); current commands are in [README.md](../README.md). No intermediate review gate remains. Role restrictions are not claimed because optional provisioning was declined. Deployment remains future work.

## 1. Two projects and one customer experience

E-commerce owns the storefront, customer-facing chat endpoints, commerce records, AI workflow, model integration, and policy retrieval. Support owns shared conversations/messages, tickets, manual operator actions, human handoffs, and in-app notifications.

The customer remains on the e-commerce website. The public support page is for the single default human operator. An AI reply and a human reply appear in the same customer conversation.

```mermaid
flowchart TB
    Customer[Customer website with embedded chat] --> EC[E-commerce backend - FastAPI]
    Operator[Public human support page] --> SU[Support backend - FastAPI]

    subgraph ECommerce[E-commerce project internals]
        Commerce[Commerce services]
        Chat[Customer chat gateway]
        AI[LangGraph workflow]
        Model[LangChain model adapter]
        Retrieval[Policy retrieval component]
    end

    EC --> Commerce
    EC --> Chat
    Chat -->|Only in AI mode| AI
    AI --> Model
    Model --> Google[Configurable Gemma via Google API]
    AI -->|Read order| Commerce
    AI -->|Fetch documents| Retrieval
    Chat <-->|Messages, ticket status, notifications| SU
    AI -->|Create ticket or request human| SU
    SU -->|Plain commerce validation/read API| EC

    subgraph PostgreSQL[One local PostgreSQL instance]
        CDB[(Commerce-owned tables)]
        VDB[(Commerce full-text policy tables)]
        CP[(E-commerce LangGraph checkpoints)]
        SDB[(Support-owned tables)]
    end

    Commerce --> CDB
    Retrieval --> VDB
    AI --> CP
    AI -->|Run traces| CDB
    SU --> SDB
```

Cross-project arrows are HTTP API calls. Neither project reads or writes the other's schema. Support's commerce read/validation endpoint is a plain data operation: it never invokes AI or calls support again, avoiding recursive integration calls.

## 2. What each backend does

| E-commerce backend | Support backend |
| --- | --- |
| Catalog, reviews, seller ratings, demo customers | Public operator queue with the default identity |
| Saved address/dummy payment selection and checkout | Ticket creation/reuse/reopening and event history |
| Orders, shipment history, refunds | Authoritative conversation history and customer-input mode |
| Customer chat and support API gateway | Manual review claims and one live-conversation slot |
| LangGraph, model integration, [tool registry](phase-3-agent-tools.md) | Waiting deadline and read-only follow-up state |
| Policy retrieval, checkpoints, AI run traces | Human messages, asynchronous updates, resolution, notifications |

Common backend layering: API route validates input → service applies business rules → owned queries access that project's tables. External clients call the other project. Tool adapters use these services/clients, never model-generated SQL.

## 3. Implemented stack

Backend manifests and root `uv.lock` record dependencies and resolved versions. Both applications run independently through uv; each serves its own frontend.

| Layer | Choice | Responsibility/status |
| --- | --- | --- |
| Both frontends | HTML, CSS, JavaScript ES modules | Served at each backend root; no Node build |
| Runtime/API | Python 3.13, FastAPI | Two independent application packages |
| Validation/server | Pydantic and Uvicorn | Typed API validation and server runtime |
| Operational database | Local PostgreSQL | Two owned schemas; no new roles provisioned |
| Database access | SQLAlchemy with psycopg | Owned mappings, queries, local transactions |
| Migrations | Alembic | Independent histories; explicit upgrade commands |
| Project integration | HTTP/JSON with httpx2 | Bounded clients and stable operation keys |
| AI workflow | LangGraph | Bounded analyze/evidence/rules/answer graph with deterministic tool dispatch |
| Model integration | LangChain `ChatGoogleGenerativeAI` | Pydantic-validated JSON plans/answers, not provider-native tool calling |
| Chat model | Google-hosted `gemma-4-31b-it` by default | Configurable; a live planner request verified, account quotas still apply |
| Workflow persistence | `langgraph-checkpoint-postgres` | Commerce-owned checkpoints, separate from support's public messages |
| Policy retrieval | BM25 + CPU FAISS, RRF and MiniLM reranking | Bounded chunks and citations; PostgreSQL persists ordinary embedding arrays; no server extension |
| Customer/operator updates | Polling saved state | Complete small-demo conversations and sequenced notifications; no model calls |
| Waiting timer | Persisted support deadline | 180-second configurable default, expiry evaluated on reads/actions |
| Evaluation/diagnostics | pytest, ai_runs, scenario fixtures | Tool steps, timing, usage/error categories, retry/concurrency checks |
| Hosting | Windows PostgreSQL locally; Supabase later | External application deployment/data transfer not performed |
| Local operation | Two Python processes | Explicit setup and launcher; no Docker requirement |

The support queue is stored in tickets/handoffs, rather than requiring a separate message broker. A dedicated background-worker service, Redis, and token streaming are unnecessary for the current first-version requirements. These can be reconsidered only if the demo workload calls for them.

## 4. One complete customer interaction

```mermaid
sequenceDiagram
    actor Customer
    participant EC as E-commerce backend
    participant AI as AI workflow
    participant SU as Support backend
    actor Human as Support operator

    Customer->>EC: My delivery is overdue
    EC->>SU: Save customer message and read conversation mode
    SU-->>EC: AI mode and conversation context
    EC->>AI: Process message
    AI->>EC: Read order and delivery promise
    EC-->>AI: Verified commerce facts
    AI->>SU: Create or reuse support ticket
    SU-->>AI: Actual ticket ID and status
    AI-->>EC: Grounded response and next actions
    EC->>SU: Save AI reply with expected mode/version
    EC-->>Customer: Ticket details in embedded chat

    Customer->>EC: Choose Connect to an agent
    EC->>SU: Queue handoff and lock customer input
    SU-->>EC: Pending status and saved waiting deadline
    EC-->>Customer: Read-only pending chat

    Human->>SU: Manually start live conversation
    SU->>SU: Check one-live capacity and update ownership
    Human->>SU: Post reply
    Customer->>EC: Poll saved changes
    EC->>SU: Fetch messages, mode, and notifications
    SU-->>EC: Human reply and chat enabled
    EC-->>Customer: Show human reply in the same widget
```

An explicit UI handoff choice can call the validated support action directly; there is no need to spend a model request interpreting a button click. Free-text requests still pass through the AI workflow when the conversation is in AI mode.

If no live conversation starts before timeout, support moves the conversation to read-only follow_up and retains the queued request. If the operator investigates asynchronously, their public updates and notifications are stored for the customer to see on return. Starting live chat is separate from picking a ticket for review.

Human mode bypasses the model. Customer messages go from e-commerce to the support message service; operator messages return through polling. On handoff, the system creates its factual status message itself rather than allowing a late AI answer to continue the conversation.

## 5. Four tool destinations

| Tool | Destination | Nature |
| --- | --- | --- |
| View order details | E-commerce service; related ticket context via support client | Structured read |
| Fetch documents | E-commerce policy retrieval component | Applicable versioned chunks searched through BM25/FAISS and cross-encoder reranking |
| Create support ticket | Support API | Validated create/reuse/reopen action |
| Connect to human | Support API | Queue request, persist deadline, lock input; manual assignment later |

The model proposes a validated JSON plan, interprets language, and drafts evidence-based answers. LangGraph's bounded workflow dispatches tools through application code. Backend services determine real deadlines, duplicate identity, allowed actions, one-live capacity, and current ownership. The model cannot execute refunds or change orders.

## 6. State ownership and reliable integration

- Commerce tables are authoritative for current products, purchased items, shipments, refund records, reviews, and demo checkout profiles.
- Support tables are authoritative for messages, ticket status/history, conversation modes, human claims, waiting deadlines, and notifications.
- LangGraph checkpoints store AI workflow progress; they do not overwrite support ownership or current ticket facts.
- ai_runs stores safe tool outcomes, model identity, and timing for evaluation; no hidden model reasoning is required.
- Each API write uses a stable operation key so a timeout/retry cannot create another ticket or reply.
- Support checks mode/version while accepting an AI mutation or reply. This closes the race where a human takes over while an external model call is still finishing.
- Each project uses local transactions. Publication across projects is acknowledged and retry-safe, not one distributed transaction.
- A missing support API response means the action is unconfirmed. The customer must not be told that a ticket/handoff succeeded until the backend confirms it.
- Polling, disabled-chat checks, queue reads, and timeout evaluation never call the model.
- One order and issue per conversation still applies, and pending cases cannot be bypassed by opening another widget.

## 7. Next phase

RAG uses six authored Markdown sources, versioned chunks capped at 2,000 characters, BM25/FAISS hybrid search and MiniLM reranking. PostgreSQL persists embeddings as ordinary arrays; pgvector is unnecessary. The original FTS implementation remains an explicit baseline. See [retrieval setup and measured limitations](retrieval.md).

Future work includes product recommendation/review understanding, hosted deployment and Supabase data transfer, authentication, production roles, and background workers if needed. Model availability/quota is account-specific; a verified planner invocation does not establish unlimited answer-generation quota. The implemented live-wait default is 180 seconds.

## References

- [FastAPI features](https://fastapi.tiangolo.com/features/)
- [SQLAlchemy PostgreSQL support](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)
- [Alembic migrations](https://alembic.sqlalchemy.org/en/latest/)
- [HTTPX async clients](https://www.python-httpx.org/async/)
- [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview)
- [LangChain Google integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai)
- [Hosted Gemma through Gemini API](https://ai.google.dev/gemma/docs/core/gemma_on_gemini_api)
- [Supabase pgvector](https://supabase.com/docs/guides/database/extensions/pgvector)
