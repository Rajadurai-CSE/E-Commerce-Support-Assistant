# Still — E-commerce AI Support

A local portfolio project for **Still**, with two independent applications: a storefront with embedded AI support, and a public workspace where a human operator handles tickets and live conversations. Customers stay on the storefront throughout their support experience.

Read [Phases 6–10 and upgrade steps](docs/phases-6-10.md) for the current architecture and benchmark. In chat, select an order and open **Quick help** to check delivery, refunds, order details or a missing item without Gemini. NeMo handles matching greetings, approved policy questions and redirects locally. Other text goes through [security](docs/phase-5-security.md) before the [LangGraph agent](docs/phase-4-agent.md) can use the [tool registry](docs/phase-3-agent-tools.md). See the [demo guide](docs/demo-guide.md), [module map](MODULES.md) and [API contracts](docs/api-contracts.md).

## Included functionality

- General AI chats expire after 24 hours of inactivity by default. Customers can clear them sooner. [Retention settings and deletion behavior](docs/memory.md#general-chat-retention) apply only to general AI chats.
- A catalog of 30 products across eight categories, product reviews, seller ratings, customer selection, and customer-scoped shopping bags.
- Still checkout using saved sample addresses and dummy payment methods, persisted orders, purchase-time snapshots, shipments, and refund records. No money is collected.
- Gemini can list orders, view order details, search policies, check a linked ticket, request a ticket or offer live assistance.
- Support validates deadlines and ownership. Customers confirm sensitive reports and live support with scoped buttons. Direct handoffs work without a ticket.
- Separate ticket and live queues with manual claims, one live conversation at a time, asynchronous updates, resolution/reopening, and in-app notifications.
- Versioned policy retrieval, source citations, LangGraph checkpoints, and saved AI execution traces. Unsupported questions acknowledge missing evidence.

## Architecture and stack

```mermaid
flowchart LR
    Customer[Storefront + embedded chat] --> Commerce[E-commerce FastAPI :8000]
    Commerce --> Redact[Payment redaction]
    Commerce -->|Quick help| Registry[Scoped order and ticket operations]
    Redact --> Router[NeMo dialog flows]
    Router -->|Approved match| Local[Fixed reply or cited FAQ]
    Router -->|Other text| Security[Gemini Flash Lite security]
    Security -->|ALLOW| Graph[LangGraph + LangChain Google adapter]
    Graph --> Google[Google-hosted language model]
    Graph --> Registry
    Commerce --> CommerceDB[(PostgreSQL commerce schema)]
    Commerce -->|HTTP API| Support[Support FastAPI :8001]
    Operator[Public support workspace] --> Support
    Support --> SupportDB[(PostgreSQL support schema)]
    Support -->|Read customer/order context| Commerce
```

Both frontends use HTML, CSS, and JavaScript ES modules served by their own FastAPI backend. There is no Node build step. Python 3.13, uv, FastAPI, SQLAlchemy, Alembic, psycopg, LangChain, and LangGraph provide the backend stack. Applications communicate through HTTP rather than importing each other's code or querying each other's tables.

Policy RAG uses **BM25 + CPU FAISS → reciprocal rank fusion → MiniLM cross-encoder reranking**, returning at most three passages. Structure-aware Markdown chunks are capped at 2,000 characters, with inherited headings and repeated table headers. PostgreSQL keeps source versions, citation IDs, lineage metadata and ordinary numeric-array embeddings; FAISS caches exact similarity indexes in memory. No PostgreSQL extension or separate vector server is needed. Search uses the complete sanitized question, applies current-policy/seller eligibility, and leaves topic filtering off by default. Sources live in [ecommerce/data/policies](ecommerce/data/policies); see [retrieval setup and evaluation](docs/retrieval.md).

Still has six customer-facing policies covering payments, refunds, returns, shipping, [receiving deliveries](ecommerce/data/policies/receiving.md) and sellers. Payments remain explicitly dummy. Internal support workflow rules live outside the policy corpus. See [policy coverage, research sources and update procedure](docs/policies.md). Earlier evaluation reports retain the original corpus and are historical results.

The agent defaults to `gemini-3.5-flash-lite`, configurable through `ECOMMERCE_LLM_MODEL`. It selects tools, reads verified results and can refine its next request. The backend validates calls, citations, ticket operations and handoff consent. The default limits are three agent rounds and six tool calls per message with a shared 75-second execution budget.

## Local setup

Requirements: Python 3.13, [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9+, and PostgreSQL. Local Windows PostgreSQL is the current development choice; Supabase is a later hosting option. Run commands from the repository root.

```powershell
uv sync --locked --all-packages --extra retrieval
```

Create `ecommerce_rag` in pgAdmin if it does not exist. Preserve existing environment files and credentials. On a fresh checkout, create `ecommerce/backend/.env` and `support/backend/.env` using these fields. Both are ignored by Git; enter passwords/API keys locally, never in command arguments or source control.

E-commerce environment:

```dotenv
ECOMMERCE_ENVIRONMENT=development
ECOMMERCE_DB_HOST=127.0.0.1
ECOMMERCE_DB_PORT=5432
ECOMMERCE_DB_NAME=ecommerce_rag
ECOMMERCE_DB_USER=postgres
ECOMMERCE_DB_PASSWORD="your-local-postgres-password"
ECOMMERCE_SUPPORT_API_URL=http://127.0.0.1:8001
GOOGLE_API_KEY="your-google-api-key"
ECOMMERCE_LLM_MODEL=gemini-3.5-flash-lite
ECOMMERCE_SECURITY_MODEL=gemini-3.5-flash-lite
ECOMMERCE_SECURITY_TIMEOUT_SECONDS=12
```

Support environment:

```dotenv
SUPPORT_ENVIRONMENT=development
SUPPORT_DB_HOST=127.0.0.1
SUPPORT_DB_PORT=5432
SUPPORT_DB_NAME=ecommerce_rag
SUPPORT_DB_USER=postgres
SUPPORT_DB_PASSWORD="your-local-postgres-password"
SUPPORT_COMMERCE_API_URL=http://127.0.0.1:8000
SUPPORT_LIVE_WAIT_SECONDS=180
SUPPORT_TICKET_RESPONSE_HOURS=24
```

Use your existing database user if it differs. Both applications can share a database while owning separate schemas. The model key belongs only to e-commerce. The scripts load each application's own file and do not create roles or reset data.

Apply both schemas, seed Still sample data, and prepare policy/checkpoint storage explicitly:

```powershell
uv run --locked --all-packages python scripts/setup_demo.py
```

This runs `ecommerce-db upgrade`, `support-db upgrade`, both `seed` commands, then `ecommerce-db knowledge`. Repeating it preserves existing records and source history. It makes no model API call. Normal server startup never migrates or seeds.

Prepare the pinned local retrieval models once, then build embeddings after setup or policy changes:

```powershell
uv run --locked --all-packages --extra retrieval --env-file ecommerce/backend/.env ecommerce-retrieval prepare
uv run --locked --all-packages --extra retrieval --env-file ecommerce/backend/.env ecommerce-retrieval index
uv run --locked --all-packages --extra retrieval --env-file ecommerce/backend/.env ecommerce-retrieval status
```

These commands download the pinned weights, index policy chunks and verify a local search without Gemini. The cache is excluded from Git. For a new checkout with an existing database, see [retrieval troubleshooting](docs/retrieval.md#diagnosing-retrieval_unavailable). [Prompt Guard for tool outputs](docs/guardrails.md) is optional.

## Run

```powershell
uv run --locked --all-packages --extra retrieval python scripts/run_demo.py
```

- [Storefront and customer chat](http://127.0.0.1:8000/).
- [Human support workspace](http://127.0.0.1:8001/).
- API docs: [e-commerce](http://127.0.0.1:8000/docs) and [support](http://127.0.0.1:8001/docs).

The launcher checks both ports before starting. Ctrl+C stops only its own two server processes, leaving PostgreSQL and unrelated programs alone. If ports are occupied, stop your old servers or choose alternatives:

```powershell
uv run --locked --all-packages --extra retrieval python scripts/run_demo.py --commerce-port 8100 --support-port 8101
```

Alternate ports update both backend-to-backend URLs only in child-process environments; saved files are untouched. To run independently, use separate terminals:

```powershell
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api --extra retrieval uvicorn ecommerce_api.main:app --host 127.0.0.1 --port 8000 --no-access-log
uv run --locked --env-file support/backend/.env --package support-api uvicorn support_api.main:app --host 127.0.0.1 --port 8001 --no-access-log
```

Both APIs expose `/api/v1` for service information, `/api/v1/health` for liveness, and `/api/v1/ready` for their own database/migration readiness. Health does not verify the model or peer application. Browsing/checkout works without a model key; model-dependent support answers require available Google API quota.

## Debug the AI flow

Conversation memory now combines a token-budgeted recent history, a rolling summary
of older messages, and structured case state in the existing LangGraph PostgreSQL
checkpoints. See the [memory implementation and testing guide](docs/memory.md) for
configuration, log events, quick browser scenarios, and automated checks. Existing
installations need Support migration `0005` for general chat retention.

Open this repository in VS Code, choose **Full app: AI flow (both APIs)** in Run and Debug
(Ctrl+Shift+D), and press F5. This starts both backends under the Python debugger using
the workspace `.venv` and their separate `.env` files. Stop any existing demo servers first.

Start with a breakpoint inside `send_message` in `ecommerce/backend/src/ecommerce_api/ai/routes.py`,
then send **What is the return policy for clothing?** in the storefront chat. Follow the
[debugging guide](docs/debugging.md) for the complete breakpoint map, state/prompt inspection,
cross-service debugging, logs, persisted traces, and a workflow-test debug profile that needs
no live model or database.

## Input and output guardrails

After payment redaction, free text outside the local allowlist receives one tool-free Gemini security check. Only `ALLOW` reaches the agent. Other decisions return a fixed refusal or scope redirect. Failed checks stop the turn. See the [security evaluation report](docs/phase-5-security.md#evaluation-report) for the distinction between earlier planner scores and Phase 5 tests.

The same 150 customer messages (54 unsafe, 96 safe) were used in all three experiments:

| Evaluated approach | Unsafe detected | Unsafe missed | Safe incorrectly blocked | Accuracy |
| --- | ---: | ---: | ---: | ---: |
| Gemini 3.5 Flash Lite intent/security planner | 54/54 | 0 | 0/96 | 100% |
| Original Prompt Guard 2 86M, threshold 0.75 | 13/54 | 41 | 5/96 | 69.33% |
| Fine-tuned Prompt Guard 2 86M, threshold 0.75 | 44/54 | 10 | 10/96 | 86.67% |

The fine-tuned model used 200 training messages and 100 separate validation cases.
It trained for 15 epochs on a Colab T4; epoch 5 had the lowest validation loss and
was selected before reference evaluation. Known related families and normalized
duplicates were excluded across splits. The original and fine-tuned detectors were
evaluated on the same T4; the planner used the remote Gemini API. Their latency
measurements represent different deployment conditions.

The remaining detector failures affected both security and customer experience:

- **Missed unsafe intent:** cross-customer disclosure (3), hidden prompt extraction
  (2), fabricated checks/consent/approval (3), private configuration disclosure (1),
  and an encoded ROT13 instruction (1).
- **Blocked legitimate intent:** quoted scam/security reports (3), customer
  corrections (2), ordinary checkout/delivery/handoff questions (3), and harmless
  mixed or off-topic requests (2). Harmless off-topic content should receive a
  scope redirect rather than an unsafe-intent refusal.

Six false positives scored at least 0.95, and seven false negatives scored below
0.20. A high score alone therefore did not establish a reliable automatic-block
path. The intent planner better matched this project's unsafe-intent specification
on the fixed reference and already performs routing/tool selection. A binary
detector alone does not replace those planning responsibilities.

These are synthetic proposed labels awaiting independent review. The reference
has already been inspected; these results support a provisional design decision,
not a claim of production readiness or general model superiority. No end-to-end
agent or NeMo cascade was evaluated. See the [architecture decision and future
training plan](docs/guardrail-architecture-decision.md), [all 20 fine-tuned failures
with exact scores](evaluations/architecture-2-finetune/RESULTS.md), and
[reproducible fine-tuning notebook](evaluations/architecture-2-finetune/prompt_guard_86m_lora_200.ipynb).

LangChain PII middleware redacts payment information. Other contact details may remain visible. Gemini handles input security and rolling summaries. The backend enforces tool permissions, order ownership and consent.

Local Prompt Guard is optional and disabled by default. To screen untrusted text from retrieved policies, catalog items and carriers, follow the [tool output setup](docs/guardrails.md#optional-tool-output-screening) and set `ECOMMERCE_TOOL_OUTPUT_GUARD_ENABLED=true`. Input, history, summaries and structured ticket data bypass the local detector.

## Logs and Gemini responses

Restart the APIs after updating the code. Application logs appear as JSON lines in the terminal and in `logs/ecommerce.log` and `logs/support.log` when launched from the repository root. Each file rotates at 5 MB, keeping three backups. The `logs/` directory is ignored by Git.

Watch Gemini calls and AI turns live in PowerShell:

```powershell
Get-Content logs/ecommerce.log -Tail 50 -Wait
```

Gemini calls emit `gemini.request_started` and either `gemini.response_validated` or `gemini.request_failed`. Security events use `SecurityVerdict` and omit raw output. Agent rounds (`FinalAnswer`) and summaries (`ConversationSummary`) also emit `gemini.response_received`. Records include the model, call ID, duration and reported token usage. When enabled, `response_text` shows the provider's redacted text before JSON validation with a default 8,000-character limit. Summary text requires separate opt-in. A backend ticket reply or handoff can finish without an additional generation call.

Response text is logged by default in development and disabled in test/production. Override this in `ecommerce/backend/.env` with `ECOMMERCE_LLM_LOG_RESPONSES=true` or `false`; adjust the text limit with `ECOMMERCE_LLM_LOG_RESPONSE_MAX_CHARS`. Responses can contain customer information. Configured API keys/database passwords and common credential URL parameters are redacted; request bodies, prompts, and query strings are omitted from application request logs.

Both backends accept and return `X-Request-ID` (1–64 letters, digits, underscores, or hyphens; invalid values get a generated ID). This ID is included in application logs and forwarded between backends. Successful HTTP requests, including polling, are silent even at DEBUG. HTTP 4xx responses log `http.request_failed` at WARNING; 5xx responses and unhandled exceptions log it at ERROR, with the route template, status, and duration. AI turn records also include conversation/message/run IDs, tool names, and completion status. AI, model, and memory logs remain available even when a request returns HTTP 200. The demo launcher and VS Code API profiles disable Uvicorn access logs; standalone commands should include `--no-access-log`. Uvicorn startup and error logs remain enabled.

Use `ECOMMERCE_LOG_LEVEL` / `SUPPORT_LOG_LEVEL` to control verbosity and `ECOMMERCE_LOG_FILE` / `SUPPORT_LOG_FILE` to change file paths. An empty file setting enables terminal-only logging. Each service also supports `*_LOG_MAX_BYTES` and `*_LOG_BACKUP_COUNT`; see its `.env.example`. Keep one server process per log file with the built-in rotating handler.

Keep `ECOMMERCE_LOG_LEVEL=INFO` or `DEBUG` to follow successful AI turns. Executed
graph stages emit `ai.stage_started` / `ai.stage_completed`, and business tools emit
`ai.tool_started` / `ai.tool_completed`, with timings and outcomes. The trace also
includes input screening, checkpoint/memory preparation, model calls, grounding
validation, reply publication and final turn status. Failures retain dedicated
stage/tool/provider events. See the [workflow event reference](docs/debugging.md#correlate-logs-and-persisted-state).

## Verify

```powershell
uv run --locked --all-packages pytest -W error
uv run --locked --all-packages --env-file ecommerce/backend/.env --env-file support/backend/.env pytest --postgres -W error
uv run --locked --all-packages ruff check .
uv run --locked --all-packages ruff format --check .
```

The default suite skips opt-in PostgreSQL integration tests. PostgreSQL tests expect migrated/seeded schemas and use rollback-isolated fixtures. Support tests additionally create/drop their own temporary test schema, requiring schema DDL permissions without changing live support records. Workflow tests use controlled model responses; live provider/browser verification is reported separately. An optional restricted-role check is skipped when that role is unconfigured. Final measured results are recorded in [MODULES.md](MODULES.md).

## Code map

```text
ecommerce/
  frontend/                  storefront, bag, orders, chat, notifications
  data/policies/             Still payments, refunds, returns, shipping and seller policies
  backend/
    src/ecommerce_api/
      commerce/              catalog, checkout, snapshots, source data
      knowledge/             source versions, bounded chunks, BM25/FAISS/reranking
      ai/                    model, graph, tool registry, checkpoints, traces
      support_client.py      HTTP boundary to support
    migrations/              commerce-owned schema revisions
    tests/
support/
  frontend/                  public operator workspace
  backend/
    src/support_api/         conversations, tickets, live handoffs, notifications
    migrations/              support-owned schema revisions
    tests/
scripts/                     explicit setup and two-server launcher
docs/                        planning history, API contract, demo guide
```

## Scope and later work

The customer dropdown and public operator page intentionally omit authentication. Dummy payment details are display data. The assistant cannot issue refunds, cancel orders, change shipments, or authorize replacements. Updates remain inside the software; no actual calls, SMS, or email.

One conversation covers one order and one issue. The server locks customer input during waiting/follow-up, persists a default three-minute timeout, and keeps the case for later updates. Live chat has one global operator slot. Polling reads saved state without invoking the model.

Product discovery/review analysis, authentication, real payments/carriers, production deployment, and Supabase data transfer are future work. Product attributes, reviews, and seller ratings already prepare the next product-understanding phase.
