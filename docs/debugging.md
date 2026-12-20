# Still — Step through the AI flow

For token budgets, rolling summaries, structured case state and log-driven memory
tests, see [Conversation memory and testing](memory.md).

Open the repository root in VS Code. The committed [debug profiles](../.vscode/launch.json)
start both FastAPI applications under the Python debugger, using the workspace `.venv`
and each application's existing `.env`. Python and Python Debugger are the required
VS Code extensions; they are already installed on the current development machine.

## Start a debug session

1. Stop any old demo servers with Ctrl+C in their terminals. Ports 8000 and 8001 must
   be available.
2. If dependencies have not been installed, run `uv sync --locked --all-packages`
   from the repository root. PostgreSQL must be running. For a fresh database only,
   follow the [local setup](../README.md#local-setup), including `scripts/setup_demo.py`.
3. Open Run and Debug with Ctrl+Shift+D. Select **Full app: AI flow (both APIs)**
   and press F5. Wait for `Application startup complete` in both API terminals.
4. Set a breakpoint on the first executable statement of `send_message` in
   [ai/routes.py](../ecommerce/backend/src/ecommerce_api/ai/routes.py), and at the
   start of `agent`, `run_tools` and `finalize` in
   [ai/workflow.py](../ecommerce/backend/src/ecommerce_api/ai/workflow.py).
5. Open the [storefront](http://127.0.0.1:8000/), choose a customer, open **Ask STILL**,
   start a new general conversation, and send **What is the return policy for clothing?**
   This exercises tool selection, document retrieval, business rules, grounded answering,
   and citations when the configured Google model is available.
6. At each breakpoint, inspect VARIABLES or hover over values. Use F10 to step over,
   F11 to enter your functions, Shift+F11 to step out, and F5 to reach the next breakpoint.
   Shift+F5 stops the compound session's two APIs.

The profiles run one Uvicorn process per service. To inspect LangGraph, LangChain,
or the Google adapter internals, change `justMyCode` to `false` in the relevant profile.
The model's internal reasoning is not available to the debugger: you can inspect the
application's prompts, provider responses, validated arguments, evidence, and tool calls.

## Breakpoint map

Set breakpoints on executable statements inside these functions. A breakpoint on a
`def` or decorator can fire during import rather than when a request enters the function.

| Stage | File and function | Inspect after the relevant assignment executes |
| --- | --- | --- |
| Browser request (optional) | [frontend/api.js](../ecommerce/frontend/api.js), `api` | `path`, `options`, POST body, HTTP response |
| Customer message | [ai/routes.py](../ecommerce/backend/src/ecommerce_api/ai/routes.py), `send_message` | `payload.content`, `saved`, `view`, `message`, conversation mode |
| Security | [ai/security.py](../ecommerce/backend/src/ecommerce_api/ai/security.py), `SecurityClassifier.classify` | `verdict`, `self.usage`, `error` on failure. Only `ALLOW` opens the graph. |
| Turn and checkpoints | [ai/service.py](../ecommerce/backend/src/ecommerce_api/ai/service.py), `process_turn` | `conversation`, `history`, `previous_state`, `turn`, `config`, `run.id` |
| Agent | [ai/workflow.py](../ecommerce/backend/src/ecommerce_api/ai/workflow.py), `agent` | `state`, `definitions`, `reply`, `rounds`, `valid` |
| Google request and response | [ai/model.py](../ecommerce/backend/src/ecommerce_api/ai/model.py), `ChatModel._structured` | Before `model.invoke`: `schema.__name__`, `system`, `data`; afterward: `message.content`, `text`, `usage`, parsed result |
| Evidence selection | [ai/workflow.py](../ecommerce/backend/src/ecommerce_api/ai/workflow.py), `run_tools` | `results`, selected order, `update["order"]`, `update["passages"]` |
| Policy retrieval | [knowledge/service.py](../ecommerce/backend/src/ecommerce_api/knowledge/service.py), `search_documents` | `query`, `topic`, `terms`, SQL `statement`, returned `result` chunks and scores |
| Tool operations | [ai/tools.py](../ecommerce/backend/src/ecommerce_api/ai/tools.py), `AssistantTools` methods | Tool arguments, returned records, `self.steps` |
| Support decisions | [ai/support_actions.py](../ecommerce/backend/src/ecommerce_api/ai/support_actions.py), `_apply_support_rules` | `issue`, deadline checks, ticket/handoff decisions, early answers |
| Grounding and citations | [ai/workflow.py](../ecommerce/backend/src/ecommerce_api/ai/workflow.py), `_answer` | `passages`, `sources`, model `result`, `supported`, `citations` |
| Cross-service boundary | [support_client.py](../ecommerce/backend/src/ecommerce_api/support_client.py), `SupportClient.request` | `method`, `path`, `payload`, `response` |
| Support persistence | [support/routes.py](../support/backend/src/support_api/routes.py), `customer_message`, `context`, `assistant`, `create_ticket`, `handoff`; then [support/service.py](../support/backend/src/support_api/service.py) | Incoming payload, database records, conversation version and mode |
| Publish and save trace | [ai/service.py](../ecommerce/backend/src/ecommerce_api/ai/service.py), after `graph.invoke`; [ai/routes.py](../ecommerce/backend/src/ecommerce_api/ai/routes.py), `session.commit()` | Graph `result`, final `tools.steps`, `run.status`, token usage, published reply |

The graph can return to the agent after reading evidence.

```mermaid
flowchart TD
    Turn[Payment redaction] --> Security[Gemini security]
    Security -->|ALLOW| Memory[Restore memory]
    Security -->|Block, redirect or failure| Fixed[Fixed reply]
    Memory --> Agent
    Agent -->|reply| Finalize
    Agent -->|calls or mandatory checks| Tools
    Tools -->|verified results| Agent
    Tools -->|backend answer, limit or handoff| Finalize
    Finalize --> Save[Save trace and publish unless handed off]
```

Use a policy question to inspect the first tool call and the subsequent answer.
Use Aarav's `DEMO-1002` with **My delivery is late. Can you check it?** to inspect
ticket creation or reuse. Then try **I cannot wait any longer** to trace consent
and handoff. A successful handoff ends AI execution.

HTTP calls cross process boundaries: F11 at `SupportClient.request` cannot jump into
the support process. Set the matching support route breakpoint and select that
session/frame in CALL STACK when it stops. Browser JavaScript is another debugger:
after the APIs start, launch **Storefront: browser JavaScript (APIs already running)**
to debug `frontend/api.js` in Chrome, or use the browser's developer tools and Network
panel. The optional Chrome profile requires Chrome to be installed.

## Inspect without calling the real model

Select **AI workflow tests: no model or database** and press F5. This runs the existing
workflow suite with controlled model/tool responses; PostgreSQL tests stay skipped
unless explicitly enabled. Set the same workflow breakpoints, inspect state, and take
as long as needed without provider quota, HTTP deadlines, or changes to saved cases.
To focus on one case, add `-k` with its test name to that profile's arguments.
This verifies application decisions, not live Google output.

## Correlate logs and persisted state

Debug API profiles enable DEBUG application logs and provider response text for the
session. They extend e-commerce's outgoing support timeout from 10 to 60 seconds.
Credentials continue to come from the ignored `.env` files. Model response logs may
contain customer text; prompts and retrieved context can be inspected while paused.
Successful HTTP requests and polling are silent, including at DEBUG. Both API
profiles disable Uvicorn access logs. HTTP failures retain `http.request_failed`
with status, duration and request ID; AI, provider and memory diagnostics remain
enabled. Restart the API processes after changing logging code or launch arguments.

```powershell
Get-Content logs/ecommerce.log -Tail 50 -Wait
Get-Content logs/support.log -Tail 50 -Wait
```

Run each log command in its own terminal. The Network panel's message POST response
includes `X-Request-ID`; search that ID in both log files to follow a single request.
`ai.turn_started`/`ai.turn_completed` identify the turn. Provider events
`gemini.request_started`, `gemini.response_received`, `gemini.response_validated`, and
`gemini.request_failed` share a `call_id`. The completion event includes `run_id`,
tool names, token usage, status, and duration.

Successful AI turns remain fully logged at `INFO`, even when successful HTTP
requests are silent. Keep `ECOMMERCE_LOG_LEVEL=INFO` (or `DEBUG`); setting it to
`WARNING` suppresses successful AI and memory events as well. The VS Code AI
profile already enables `DEBUG`.

| Event | Details |
| --- | --- |
| `ai.turn_started` | Conversation, input message and run IDs. |
| `ai.input_screened` | Whether the current input was blocked. |
| `ai.checkpoint_loaded` | Existing state presence and summary sequence cursor. |
| `memory.*` | Context selection, compaction and structured case updates. |
| `ai.stage_started` / `ai.stage_completed` | Graph stage (agent, tools or finalize), agent round, duration, selected/executed tools, passage count, answer readiness, citations, pending check and handoff state. |
| `gemini.*` | Model request, response, validation, token usage and failures. |
| `ai.tool_started` / `ai.tool_completed` | Business tools and backend context/ticket reads, with duration and source IDs or action outcome. Retrieval failures use `ai.tool_failed`. |
| `ai.answer_validated` | Whether the model's answer and citations passed grounding checks. |
| `ai.stage_failed` / `ai.tool_failed` | Failed stage/tool name and safe exception type. |
| `ai.reply_published` | Saved assistant reply ID, citation count and outcome. |
| `ai.turn_completed` | Final outcome, tools, tokens and total duration; successful turns are INFO, failed/superseded/blocked turns WARNING. |

Social turns run the agent and finalize. New
stage/tool events log metadata rather than raw queries, conversation text or tool
payloads. Existing provider-response and memory-content settings still control
optional text logging.

To follow the complete AI workflow without routine HTTP traffic:

```powershell
Get-Content logs/ecommerce.log -Tail 100 -Wait |
    Select-String 'ai\.|gemini\.|memory\.|guardrail\.|retrieval\.'
```

After the request commits, inspect recent executions in pgAdmin:

```sql
SELECT id, conversation_id, input_message_id, model_id, status,
       tool_steps, input_tokens, output_tokens, error_code,
       started_at, finished_at
FROM commerce.ai_runs
ORDER BY started_at DESC
LIMIT 20;
```

To see the latest checkpoint while paused after `graph.invoke` and still inside
`with checkpoint_store(...)`, evaluate `graph.get_state(config).values` in the
Debug Console. `config["configurable"]["thread_id"]` is the conversation ID.
Use the saved `previous_state` variable to inspect state from before the current turn.

## Common debugging issues

| Symptom | Action |
| --- | --- |
| Breakpoint never hits | Confirm the request is reaching the debug server on port 8000 and the conversation is in AI mode. Human-mode messages bypass `process_turn`. Use a fresh conversation. |
| Hollow/unverified breakpoint | Open this repository root, use the `.venv` interpreter, and wait until the module loads. Put the breakpoint inside the function. |
| Port already occupied | Stop the old launcher/server before F5. Do not run `run_demo.py` alongside the debug compound. |
| Support call fails while paused | Resume within the 60-second outgoing support deadline. Support's callbacks to commerce still use a 5-second timeout; avoid pausing commerce callback routes while support is waiting. For unrestricted inspection use the workflow-test profile. |
| Duplicate message gives no new AI run | Requests are idempotent by client message ID. Send a new message through the widget. |
| Readiness returns 503 | Check PostgreSQL and setup using `/api/v1/ready` on each API. The debug profiles do not migrate or seed. |
| Model fallback instead of answer | Break in `ChatModel._structured` or the `except ModelUnavailable` block in `process_turn`, and inspect `gemini.request_failed`. Check the configured model, API key, and quota. |
| Exception breakpoints stop inside libraries | Begin with uncaught exceptions only. To investigate handled failures, place a breakpoint in the application exception handler or temporarily enable raised exceptions. |

VS Code reference: [Python debugging](https://code.visualstudio.com/docs/python/debugging)
and [debugger controls](https://code.visualstudio.com/docs/debugtest/debugging).
