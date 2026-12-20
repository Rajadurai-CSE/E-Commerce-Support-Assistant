# Still V2 · Phase 2 · Tickets and human support

[Agreed rules](phase-0-business-rules.md) · [Order evidence](phase-1-order-support.md) · [API contracts](api-contracts.md)

## Customer experience

| Situation | Customer sees | What happens |
|---|---|---|
| A specific delivery or pending refund has missed its promise | Ticket number, status, saved response deadline and View ticket | Support creates or reuses the case. The customer can keep chatting. |
| The same customer asks for an update | The existing case and remaining time or posted progress | A follow-up leaves the original deadline intact. |
| An operator picks up the case or acknowledges it | Review status or a public message | The response clock continues. |
| The response deadline arrives without meaningful progress | Continue waiting and Connect to an agent | Nothing enters the live queue until the customer requests a connection. |
| An operator supplies a substantive update | The public reply in chat and the latest progress on the ticket | The initial response commitment is satisfied. The system sets no replacement deadline. |
| A missing item or delivery dispute remains after checks | An immediate choice on the verified case | A short confirmation answers the pending check. A prior explicit request for help with the same issue can carry through the checks. |
| A customer reports a suspected unauthorized payment, or an operator flags an unresolved high-concern case | A choice of live support | The customer decides whether to connect. No payment credentials are needed. |
| A customer requests a person | A question about their issue, or the response window and a choice for an existing ticket | Repeated insistence or a clear refusal to wait after a ticket opens can queue the request directly. |
| A model fails or cannot substantiate an answer | A safe retry or a request for clarification | Existing eligibility remains available. The error alone grants no new eligibility. |

## How the decision works

The [LangGraph workflow](../ecommerce/backend/src/ecommerce_api/ai/workflow.py) still plans and gathers evidence. Its action step reads linked cases before writing another ticket and uses the actual support response to compose ticket replies. This skips the answer model on these paths. There is no extra classification or judging call.

The [support policy](../support/backend/src/support_api/escalation.py) computes eligibility from the stored case and server time. The [transaction service](../support/backend/src/support_api/service.py) checks again before it queues a handoff. The storefront refreshes this decision even when the conversation version is unchanged. The stored `escalation_choice` records history. Only `escalation_eligible` controls the button.

The support API requires a current customer message for typed requests and serious-issue reports. It checks the planner's interpretation against English phrases and owned commerce records where relevant. Unrecognized wording may need clarification. The demo relies on an operator to flag other unresolved high-concern cases. No confidence score can trigger a transfer.

## Operator workflow

- Use **Pick for review** to investigate. This leaves AI chat open.
- When posting a public reply, mark progress only for investigation findings, a verified outcome, or a concrete next step. Leave it clear for receipts and routine acknowledgements. The latest marked reply is visible on the ticket.
- Use the high-concern checkbox to offer live help with an unresolved urgent issue. The flag lasts until resolution. Reopening clears previous progress and priority and starts a fresh response window.
- **Start live chat** accepts an existing customer request. The workspace includes the issue, available order and subject references, progress and confirmed checks. Only one conversation can be live at once.
- The response window defaults to 24 hours (`SUPPORT_TICKET_RESPONSE_HOURS`). Live waiting defaults to 180 seconds (`SUPPORT_LIVE_WAIT_SECONDS`). Live timeout preserves the queued case for follow-up. It never creates another request.

## Updating an existing installation

Stop both services and run these commands from the repository root with the intended local environment files.

```powershell
uv run --locked --all-packages --env-file support/backend/.env support-db upgrade
uv run --locked --all-packages --env-file ecommerce/backend/.env ecommerce-db knowledge
```

Restart both services together. For a fresh checkout, [normal demo setup](../README.md#local-setup) includes these steps.

The [support migration](../support/backend/migrations/versions/0002_response_window.py) adds nullable fields. Existing deadlines stay unchanged. Historical replies have no progress classification, so an older open case may be eligible until an operator posts a marked update. Knowledge seeding retires the obsolete `global:support` policy while retaining its documents and chunks for prior citations.

## Verification

Run `python -m pytest --postgres` in the configured test environment with migrated and seeded test schemas. The [support tests](../support/backend/tests/test_escalation.py) advance a controlled clock to either side of the deadline. The [workflow tests](../ecommerce/backend/tests/test_ai_workflow.py) use scripted plans. These tests require no Gemini calls.
