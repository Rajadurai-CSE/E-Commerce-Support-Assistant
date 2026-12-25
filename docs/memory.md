# Conversation memory and testing

The assistant now uses recent messages within a token budget, a rolling summary of
older messages, and structured case state. The support service still owns the full
transcript. Summarizing a conversation leaves the original messages in place.
The agent receives the selected history and memory. [Local and structured turns](phases-6-10.md)
skip checkpoint access. The next agent turn picks up their accepted transcript entries.

## General chat retention

General AI chats expire after **24 hours of inactivity** by default. The clock starts
at creation for an empty chat and resets on each new customer message. Reading the
chat, polling, retrying a message and receiving a reply leave the clock unchanged.
Order conversations, tickets and queued or active human support are excluded.
A question already forwarded into an order chat stays in that order's history.

**Clear chat** asks for confirmation and opens an empty conversation with a new ID.
The storefront posts `expected_version` to
`/api/v1/customers/{customer_id}/conversations/{conversation_id}/clear`.
Support checks ownership, scope and version so a stale tab cannot erase newer messages.
Expired chats reject access immediately. Listing or resuming chats removes expired
general chats for that customer, and a periodic worker handles unattended chats.

Support permanently deletes the transcript and queues the old ID in the same
transaction. Commerce attempts cleanup immediately for manual clears. Its worker
also processes pending IDs on every sweep. It deletes the LangGraph thread
(including earlier summaries, writes and blobs) and AI run records before
acknowledging the ID. If either service is unavailable, pending IDs survive a restart.
Temporary chats suppress model response and memory content debug logging.
Deletion leaves existing logs and database backups unchanged.

| Setting | Default | Where to configure |
| --- | ---: | --- |
| `SUPPORT_GENERAL_CHAT_RETENTION_HOURS` | 24 | [Support environment](../support/backend/.env.example) |
| `SUPPORT_GENERAL_CHAT_CLEANUP_BATCH_SIZE` | 100 | [Support environment](../support/backend/.env.example) |
| `ECOMMERCE_GENERAL_CHAT_CLEANUP_INTERVAL_SECONDS` | 3600 | [Commerce environment](../ecommerce/backend/.env.example) |

Set overrides in the corresponding backend's `.env` and restart that service.
Changing the retention period applies to existing general chats too. The worker
processes one batch per interval while Commerce runs, so physical deletion can
lag behind expiry, especially during a backlog.

For an existing installation, apply Support migration `0005` before restarting
both services. It initializes the clock from each chat's last customer message.

```powershell
uv run --locked --no-sync --env-file support/backend/.env support-db upgrade
```

## What is persisted

The existing commerce-owned LangGraph checkpoints store these additional fields:

| Field | Purpose |
| --- | --- |
| `conversation_summary` | Compact account of older conversation; historical claims, not fresh evidence. |
| `summarized_through_sequence` | Last transcript sequence successfully summarized. |
| `case_state` | Current backend customer/order/ticket links, issue, mode, escalation choice, pending question, affected item, customer-reported check confirmation, and source message IDs. |
| `memory_scope` | Customer, order and selected order item used to invalidate incompatible checkpoint memory. |
| `current_message_id` | Provenance for case updates from the current customer message. |

Case links are refreshed from support records, not extracted by a language model.
Item corrections replace the previous item and clear its old check confirmation.
Social turns preserve unresolved slots. Support alone supplies confirmation state,
response status and escalation eligibility. The existing support lifecycle marker
clears unfinished checks and structured customer claims after handoff/reopening;
the summary remains historical context. Current order/ticket data and retrieved
policy passages remain the evidence for factual answers.

The existing checkpointer stores these fields. Existing threads start with
an empty summary and progressively summarize their stored transcript.

## Budgets and failure handling

| Environment variable | Default | Meaning |
| --- | ---: | --- |
| `ECOMMERCE_MEMORY_HISTORY_TOKENS` | 2400 | Maximum estimated tokens in recent history, including its message metadata. |
| `ECOMMERCE_MEMORY_SUMMARY_TOKENS` | 500 | Maximum estimated tokens in the saved summary. |
| `ECOMMERCE_MEMORY_SUMMARY_INPUT_TOKENS` | 6000 | Maximum estimated summary input data per batch. |
| `ECOMMERCE_LLM_INPUT_TOKEN_BUDGET` | 24000 | Maximum estimated whole provider input: instructions, output schema, data and framing allowance. |
| `ECOMMERCE_MEMORY_LOG_CONTENTS` | false | Explicitly log summary and case values for local inspection. |

Counts are local **estimates: UTF-8 byte length divided by three, rounded up**.
They are not the Gemini tokenizer and do not guarantee an exact provider token
limit. This avoids a separate token-counting network call on every request and
accounts for non-ASCII text better than a character-only heuristic. Actual usage
continues to appear in `gemini.response_received` and `ai.turn_completed`.
The provider output cap remains 1,400 tokens, separate from the input budget.

The current customer message is sent separately, once; it is not duplicated in
history. Whole recent messages are retained in chronological order. On overflow,
older messages are summarized and the recent suffix is reduced toward two-thirds
of its budget to leave room for subsequent turns. The previous summary is merged
with only messages beyond its sequence cursor. Each turn makes at most four
summary calls to bound catch-up work. Normal short conversations make none.

Only customer messages from completed, accepted Phase 5 turns can re-enter history.
The service redacts payment data in history and in generated and reused summaries.
Gemini creates summaries when needed. Prompt Guard never processes memory.
An invalid or oversized summary or a model failure leaves the last good summary
and cursor intact. Recent history stays bounded. Omitted messages can be retried
on a later turn. If the whole prompt exceeds
the configured input estimate budget, no provider request is sent and the existing
saved-message/human-support recovery is used (`context_budget_exceeded`).

## Quick manual test

1. Add these temporary values to your ignored `ecommerce/backend/.env`:

   ```dotenv
   ECOMMERCE_MEMORY_HISTORY_TOKENS=256
   ECOMMERCE_MEMORY_SUMMARY_TOKENS=256
   ECOMMERCE_MEMORY_LOG_CONTENTS=true
   ```

2. Restart the APIs using the normal launcher or VS Code debug profile. Gemini and the
   policy retrieval models must already be available as
   described in the README. This test uses live model quota; summary operations
   add calls when history exceeds the budget.

3. In another PowerShell terminal, watch the relevant JSON log lines:

   ```powershell
   Get-Content logs/ecommerce.log -Tail 100 -Wait |
       Select-String 'memory\.|gemini.request_started|ai.turn_completed'
   ```

4. Open a new general chat. Ask **What is the return policy for clothing?** Then
   exchange several brief messages such as **Thanks**, **Hello again**, and
   **What can you help with?** until `memory.summary_updated` appears. Ask
   **And for footwear?** The planner should use the older return-policy context
   to retrieve footwear return information and answer with current citations.
   Check the reply after the original message leaves `recent_sequences`.
   General chat omits `memory.context_debug` even with content logging enabled.

5. In a separate order chat, select **Aarav / DEMO-1007** and send **My tote bag is
   missing from the delivered box.** The assistant should ask about checking the
   parcel. Exchange several greetings to push the original report out of recent
   history. The next `memory.context_debug` should retain `affected_item`, its
   `affected_item_source_message_id`, and `pending_check=missing_item_checks`.
   Then say **Yes, I checked the parcel contents and the item is missing.** The
   normal missing-item handoff should still work. Greetings alone must not cause
   a handoff or mark checks completed.

6. Before confirming checks in another fresh missing-item chat, correct the item:
   **Actually, the T-shirt is missing, not the tote bag.** On the following turn,
   inspect `case_state`: the affected item and source message ID should change.
   Its old `customer_confirmed_checks` must not be carried to the new item. The
   model may normalize the name; provenance updates require an extracted name
   present in the customer's current message.

7. Restart both APIs and continue the same conversation. Summary and cursor should
   survive through PostgreSQL checkpoints. An already summarized sequence should
   not appear again in `memory.summary_started.from_sequence`. A fresh conversation
   or another customer should start with an empty case and summary.

Restore `ECOMMERCE_MEMORY_HISTORY_TOKENS=2400`,
`ECOMMERCE_MEMORY_SUMMARY_TOKENS=500`, and
`ECOMMERCE_MEMORY_LOG_CONTENTS=false` after testing. Debug contents may include
customer information; payment credentials and configured secrets are redacted by
the existing logging boundary. Summary provider response text is also hidden by
default, even when ordinary development model-response logging is on.

## Reading the logs

| Event | What to inspect |
| --- | --- |
| `memory.context_built` | `history_estimated_tokens <= history_budget`, selected sequences, blocked count, summary size and cursor. |
| `memory.summary_started` | First/last sequence and number of older messages in this summary batch. |
| `memory.summary_updated` | Successful cursor advance and bounded summary size. |
| `memory.summary_failed` | Safe error category; cursor remains unchanged for that batch. |
| `memory.case_updated` | Changed field names, pending check, affected-item presence and customer confirmation. |
| `memory.context_debug` | Opt-in summary, case state and IDs of selected recent messages before planning. New case updates are visible on the next turn. |
| `memory.workflow_reset` | Pending workflow state cleared after a support lifecycle change. |
| `memory.scope_reset` | Incompatible customer, order or item checkpoint memory discarded. |
| `memory.summary_reset` | Summary rebuilt after its configured budget was reduced. |
| `gemini.request_started` | Whole-input estimate and budget; `operation=ConversationSummary` identifies summary calls. |

`unsummarized_omitted_messages > 0` means some older messages could not be summarized
within that turn's work/budgets. Inspect `memory.summary_failed` and provider logs;
the recent suffix is still bounded. This is a degraded-memory signal, not proof
that everything outside the recent window was preserved.

## Automated checks without live API calls

From the repository root, using the existing environment:

```powershell
.venv/Scripts/python.exe -m pytest ecommerce/backend/tests/test_memory.py -v -W error
```

These checks cover rolling summary cursors, token estimates with multilingual
text, bounded catch-up batches, summary failure/retry,
payment redaction, item correction provenance, customer isolation, graph restart,
support lifecycle resets, both provider payloads and the whole-input guard.
They use a real LangGraph in-memory checkpointer and controlled model responses.

For the existing service tests against an already migrated and seeded local
PostgreSQL database:

```powershell
uv run --locked --all-packages --env-file ecommerce/backend/.env --env-file support/backend/.env pytest ecommerce/backend/tests/test_ai_service.py --postgres -W error
```

Useful breakpoints are `prepare_memory` and `remember_case` in `ai/memory.py`,
`_run_workflow` in `ai/service.py`, and `_structured` in `ai/model.py`. Inspect the
`previous_state`, `memory`, `turn`, `system_prompt`, and `data` variables to see
the exact application context before the provider request.
