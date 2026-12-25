# Still V2 · Phase 3 · Tools and contextual guidance

[Order support](phase-1-order-support.md) · [Ticket and handoff rules](phase-2-ticket-escalation.md) · [Registry](../ecommerce/backend/src/ecommerce_api/ai/tool_registry.py) · [Contracts](../ecommerce/backend/src/ecommerce_api/ai/tool_contracts.py)

The registry validates each call independently and exposes the tools for the current conversation. [Phase 4](phase-4-agent.md) binds these schemas to the Gemini agent on each round.

## What the model can request

| Tool | Model inputs | Availability and effect |
|---|---|---|
| `list_customer_orders` | Optional limit and offset | General chat shows a clickable order picker. The storefront reads the customer's paginated order list. |
| `view_order_details` | Optional focus and item name | Order chat reads its linked order. A selected item limits the returned lines, parcels and refunds. |
| `search_policies` | Query and optional topic | In AI mode, search current store policies. Optionally screen passage text and metadata. Only citable results reach the answer step. |
| `get_ticket_details` | None | An AI conversation with a linked case can read its status, response deadline, remaining time and progress timestamp. Customer and ticket identifiers come from the conversation. |
| `create_support_ticket` | Issue type, description and optional item or reference | Requires screened order evidence from this turn. A linked case enables ticket lookup instead. |
| `escalate_to_human` | Reason and summary | Requests customer confirmation. Live support works without an existing ticket. |

The agent receives `chat_definitions()` for the current conversation. Only order chats expose the order read and ticket creation tools. The order read schema omits order numbers. The controller uses the linked order even when the model repeats a number. A different-order request returns directions to the order menu. All tools are unavailable in human, waiting, follow-up and closed modes. The registry refreshes the conversation before ticket reads and live handoffs. A changed version or scope invalidates the current turn. Support checks consent and eligibility again in its own transaction. The separate customer Connect button continues to use the Support choice endpoint.

## What a tool returns

The registry exposes `names()`, `definitions()` and `execute(name, arguments)`. Construct it with request-scoped [operations](../ecommerce/backend/src/ecommerce_api/ai/tools.py). The registry reads the [optional tool screening setting](guardrails.md#optional-tool-output-screening) from those operations. Each execution returns a serializable `ToolResult`.

| Field | Meaning |
|---|---|
| `status` | Success, clarification required, no match, denial or operational failure |
| `data` | Scoped records and outcomes. Order snapshots exclude addresses and payment profiles. Ticket views omit private notes, transcripts and operator context. |
| `evidence` | Record references or policy document and chunk IDs |
| `guidance` | Fixed backend instructions selected from verified conditions |
| `allowed_actions` | Tool names available after the operation |
| `completed_actions` | Confirmed outcomes such as `ticket_created`, `ticket_reused`, `ticket_reopened` or `handoff_queued` |
| `error` | Safe error code and message when an operation fails or is denied |

## How an overdue order works

1. The registry reads the selected order. Looking up a return policy for a late order has no ticket side effect.
2. When Gemini requests a delay ticket, the registry asks the [order service](../ecommerce/backend/src/ecommerce_api/commerce/order_support.py) to identify the relevant missed promise. Ambiguity leads to a question about the affected item or reference.
3. The backend applies the requested operation using a stable message and subject key. Support verifies ownership and deadlines and returns the actual outcome. The model cannot directly create, reopen or deduplicate tickets.
4. The [result builder](../ecommerce/backend/src/ecommerce_api/ai/tool_results.py) combines order and ticket evidence, records what happened and supplies guidance. A new ordinary ticket calls for the recorded deadline and a wait recommendation. An eligible case can offer live support. An accepted handoff terminates the turn.
5. Ticket and handoff responses remain deterministic. For grounded answers, the workflow sends tool guidance separately from passage text. It resets guidance on each new turn. No extra generative model call is required.

## Verification and rollout

The registry logs tool name, outcome, elapsed time and evidence IDs. Failed calls expose safe categories. Raw queries, result bodies and unknown tool names are excluded from tool traces. Existing provider and message logging settings are separate.

[Independent tool tests](../ecommerce/backend/tests/test_tool_registry.py) check schemas, scoped reads, screening, stale permissions, consent and actual PostgreSQL order records. [Graph tests](../ecommerce/backend/tests/test_ai_workflow.py) exercise the agent using scripted responses. Run `python -m pytest` in the project environment, adding `--postgres` for database integration tests against a migrated and seeded test database.

See the [support migration](phase-2-ticket-escalation.md#upgrade).
