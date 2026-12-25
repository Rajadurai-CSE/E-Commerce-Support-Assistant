# Still support · Phases 6–10

The storefront and operator workspace share the same Support API. The commerce service owns routing and agent execution. Support owns the transcript, current version, ticket, handoff and verification state.

## Phase 6 · NeMo Guardrails

[Colang flows](../ecommerce/backend/src/ecommerce_api/ai/local.co) define greetings, thanks, goodbyes, harmless redirects and three policy topics. The [router](../ecommerce/backend/src/ecommerce_api/ai/local.py) compiles each intent with the NeMo flow engine once per process. It accepts only a single approved bot intent per flow. No embeddings or provider credentials are needed.

Payment redaction runs first. The router accepts only short ASCII messages matching an entire phrase after case, whitespace and trailing punctuation normalization. For example, “Hi!” is local. “Hi, where is my order?”, “yes”, “OK” and corrections go to security. An outstanding human request or a message replacing a confirmation also skips local routing. A broken flow configuration falls back to security. Fixed replies have no tool access.

The return window, standard delivery time and refund method answers require an active global policy, the approved document digest and an exact excerpt in one of its chunks. Their citations identify that version and chunk. A changed or missing source disables the shortcut. To renew approval, review the full revised policy and its exceptions, update the digest and excerpt together in `local.py`, ingest the source and run the PostgreSQL checks. Re-ingestion alone cannot authorize new wording.

## Phase 7 · Quick help

### Order and item selection

Run `uv run --locked --no-sync --env-file support/backend/.env support-db upgrade` to apply Support migrations through `0005_general_chat_retention`. Restart both services and refresh the storefront. See [general chat retention](memory.md#general-chat-retention) for the expiry and cleanup settings.

General chat stays separate from order chats. A purchase question displays recent orders with product names and a **View all orders** button. Clicking a card opens or resumes that order chat and submits the original question there. The order menu also opens chats directly without forwarding a question. An active human conversation or pending confirmation blocks automatic forwarding.

An order chat starts on **Entire order**. Choose an item to focus on its shipments, refunds and support subjects. Only a UI selection changes the saved item. Switching clears pending confirmation and starts fresh model context. Prior messages remain visible and linked tickets keep their original subject. If the latest reply requested an item, selecting it continues the question. An ordinary item switch makes no model call.

The storefront sends `resume: true` when opening a conversation. It posts `expected_version`, `item_id` (null for the whole order) and an optional `prompt_id` to `/api/v1/customers/{customer_id}/conversations/{conversation_id}/selection`. Support verifies ownership and item membership. It retrieves only the customer question immediately preceding a current assistant picker and deduplicates retries in the destination chat. Forwarded questions go through the normal input checks. No authorization or confirmation transfers between chats.

### Quick actions

In **Ask STILL.**, choose an order and open **Quick help**. A general chat links to the order selector and the customer's tickets. The panel hides during confirmation and outside AI mode.

| Action | Selection | Effect |
| --- | --- | --- |
| `details` | Linked order | Read status, items and parcels |
| `tracking` | Parcel for a split order | Check the delivery promise |
| `refund` | Refund when several exist | Check the refund promise |
| `missing_item` | Required order item | Explain a separate delivery or ask for verification |
| `ticket` | Linked ticket | Read status, updates and response deadline |

Tracking and refund checks open or reuse an investigation for a verified missed promise when the chat has no ticket. An already linked case stays linked. Multiple records without a selection yield a clarification. A missing item requires a separate, scoped confirmation before creating a ticket. No action issues money or joins the human queue.

Send a structured request to `POST /api/v1/customers/{customer_id}/conversations/{conversation_id}/actions`. For example, for version 3 of an order conversation, send

```json
{"action":"tracking","request_id":"83254786-606c-40ea-a9d9-9259be1571a5","expected_version":3}
```

Supply `subject_id` from the chosen order's shipments, refunds or items when applicable. Use a new UUID per operation and reuse it for retries. The endpoint returns the refreshed conversation. Support checks the expected version, AI ownership and pending choices when admitting a new action. On conflict, refresh the conversation. The body accepts no free text, alternate identity, arbitrary tool names or consent flags. The [implementation](../ecommerce/backend/src/ecommerce_api/ai/self_service.py) uses the same registry and order assessments as the agent. Confirmation and handoff buttons use the existing [choice endpoint](api-contracts.md).

## Phase 8 · Conversation state

Local and structured actions are saved and traced without opening a checkpoint. The next security-approved agent turn can see accepted entries from these turns. Successful, error-free runs from `architecture2-v2` and `architecture2-v3` qualify. Failed, blocked, redirected, human-only and superseded customer turns and their assistant notices stay out of raw history. Support retains the full transcript.

The [memory layer](../ecommerce/backend/src/ecommerce_api/ai/memory.py) carries unresolved questions and affected item provenance across compatible turns. Customer, order, ticket, issue and lifecycle boundaries clear incompatible slots. Old confirmation flags cannot authorize operations. The current response status and escalation eligibility come from Support. A checkpoint for a turn that failed to publish is discarded when restoring context. The rolling summary is historical. Every agent turn starts with fresh tool calls, evidence, references and execution counters.

## Phase 9 · Reliability and observability

`ECOMMERCE_TURN_TIMEOUT_SECONDS` defaults to 75. The service caps provider timeouts at the remaining budget, checks agent rounds and tool dispatch, and rechecks before writes after refreshing Support. Already running database or HTTP operations can finish after this budget. The existing default limits of three agent rounds and six tool calls apply independently.

The adapter rejects duplicate JSON fields, provider blocks and incomplete finishes. Repeated call IDs and competing writes stop execution. An order response is rendered from verified fields. Stale reply and fallback publication checks protect conversations during takeover.

For broad shipping policy questions the workflow adds delivery dates, coverage, charges and tracking to the search. Gemini summarizes relevant rules in plain text. The workflow requires a nonempty answer and at least one citation, and checks every citation against passages accepted during this turn. Empty drafts and missing or invented citations produce a clarification without raw passages. This check establishes where the cited evidence came from. It cannot detect an inaccurate paraphrase, an omitted exception or an irrelevant citation. There is no additional verification call.

`ai.turn_routed` and `ai.turn_completed` record the route, version and timing. Completion includes provider requests, token counts, tool count, status and error code. The existing `commerce.ai_runs` table records the provider (`nemo`, `storefront` or `google`), model or route, tool steps and outcome. For shared environments disable `ECOMMERCE_LLM_LOG_RESPONSES` and `ECOMMERCE_MEMORY_LOG_CONTENTS` to keep optional debug text out of logs.

## Phase 10 · Upgrade and verify

From the repository root, use Python 3.13 and the locked workspace. Existing installations need the [direct handoff migration](phase-2-ticket-escalation.md#upgrade) and the current commerce knowledge setup. These phases reuse existing schemas and checkpoints. No data reset or new database migration is required.

```powershell
uv sync --locked --all-packages --extra retrieval
uv run --locked --no-sync python evaluations/phase-10/evaluate.py
uv run --locked --no-sync --env-file ecommerce/backend/.env python evaluations/phase-10/evaluate.py --postgres
uv run --locked --no-sync --env-file ecommerce/backend/.env --env-file support/backend/.env python -m pytest -q --postgres
```

The first evaluation checks routing definitions without a database. The second checks actual FAQ citations and seeded order reads. Use migrated, seeded test databases for the integration suite. See [benchmark results](../evaluations/phase-10/RESULTS.md). To summarize measured traffic, add `--log logs/ecommerce.log` to the evaluation command. The report deduplicates completion events by run ID and excludes older releases.

Restart Support first, then Commerce, and refresh the storefront. Verify that “Hi!” and a listed FAQ work with Gemini unavailable, a selected order shows Quick help and a typed “yes” cannot submit a verification. To disable the local text shortcuts, set `ECOMMERCE_LOCAL_ROUTER_ENABLED=false` and restart Commerce. Structured actions remain available. For a full rollback, restore the previous storefront and Commerce release together, then the compatible Support release. Keep existing transcript and run records.
