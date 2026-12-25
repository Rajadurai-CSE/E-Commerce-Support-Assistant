# Phase 4 · Gemini agent in LangGraph

A single [Gemini adapter](../ecommerce/backend/src/ecommerce_api/ai/model.py) handles native tool requests and final replies. The separate intent classifier has been removed. The current [Phase 5 security layer](phase-5-security.md) runs after payment redaction and before the graph.

```mermaid
flowchart LR
    Start([START]) --> Agent
    Agent -->|native tool requests| Tools
    Tools -->|verified results and guidance| Agent
    Agent -->|validated final reply| Finalize
    Tools -->|backend reply, handoff or limit| Finalize
    Finalize --> End([END])
```

## What happens on a turn

1. The [turn service](../ecommerce/backend/src/ecommerce_api/ai/service.py) screens the message, restores scoped memory and clears the previous turn's calls, evidence, citations and counters.
2. The [agent](../ecommerce/backend/src/ecommerce_api/ai/workflow.py) binds the [available tools](phase-3-agent-tools.md) on each model round. A linked ticket enables its read tool. Gemini selects every tool call. Requesting a ticket or live assistance requires a separate call after any necessary reads. The first completed action or verification question ends the turn.
3. The controller validates each batch before execution. It checks tool names, arguments, call IDs, repeated requests, order references and limits. Independent reads share one database session and run in sequence. The registry checks ownership and optionally screens untrusted tool text. A batch can read both an order and a policy in one model round.
4. [Support rules](../ecommerce/backend/src/ecommerce_api/ai/support_actions.py) compare the request with current records. The order tool accepts a focus and an optional customer-supplied item. A general lookup or return check alone must not open a delay ticket. The backend verifies missed promises, asks about ambiguous parcels, checks pending confirmations and handles serious cases. Support checks the version and consent again before handoff. A queued handoff ends AI execution and suppresses the assistant message.
5. For further reasoning, the adapter pairs each tool result with its original call ID. It retains Gemini's signed messages in the current turn only, outside graph checkpoints. The agent can use the results and backend guidance to choose another lookup. Retrieved text and conversation history are untrusted. See [LangChain's Gemini integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai).
6. The controller validates final JSON and resolves citations only from accepted chunks. Missing evidence, invalid citations and repeated calls have safe fallbacks. Gemini selects a response type for conversation and order details. The backend renders the selected response using trusted fields. For policies it displays Gemini's nonempty answer when every citation belongs to the current turn and at least one citation is present. The controller does not independently verify the claims. Ticket confirmations come from support results. Finalization updates case memory and records tool traces. Publication still uses the conversation version.

## Call budget

| Example path | Agent calls |
| --- | ---: |
| Gemini security blocks the turn | 0 |
| Greeting or direct clarification | 1 |
| Read a linked ticket | 1 |
| Read an order and request a verified delay ticket | 2 |
| Read order and policy together, then answer | 2 |
| Read order, use its item to search policy, then answer | 3 |

These counts describe paths through the graph. They are not measured averages. Long conversations can also trigger a separate rolling summary. No extra model judges answers or classifies business intent.

The default model is `gemini-3.5-flash-lite`. Set `ECOMMERCE_AGENT_MAX_ROUNDS` (default 3, range 1–6) and `ECOMMERCE_AGENT_MAX_TOOL_CALLS` (default 6, range 1–12) to bound the loop. Each validated public call in a batch counts separately. Support validates writes and consent independently. A final round can still finish a verified business operation. Without a verified backend reply, exhausted rounds return the fallback. The input budget includes tool declarations and the current exchange.

## Verification and rollout

Run `python -m pytest ecommerce/backend/tests/test_ai_workflow.py tests/test_ai_tracing.py` for scripted turns and an SDK test with the Google endpoint mocked. Use `python -m pytest --postgres` with migrated, seeded **test databases** for integration coverage. These tests do not require a live Google key. See the [debugging guide](debugging.md) for stage traces.

Apply the [direct handoff migration](phase-2-ticket-escalation.md#upgrade) before restarting both backends. Check the configured model override when upgrading from older example environment files.
