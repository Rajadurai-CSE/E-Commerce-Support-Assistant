# Still V2 · Phase 0 · Business rule inventory

[Current architecture](phase-0-architecture.md) · [Performance baseline](phase-0-performance.md)

**Ticket creation and live support are separate decisions.** For an ordinary verified delay, V2 opens or reuses the case, gives the customer the recorded response deadline and shows View ticket. A missed deadline without a meaningful update enables a choice. The customer decides whether to connect.

The V1 column describes the inspected implementation. The V2 column records intended behaviour for later phases. Nothing here enables a new action in the running application.

## 1. Order and policy decisions

| Situation | V1 | V2 decision |
|---|---|---|
| Customer and order scope | The gateway uses the selected demo customer. Order reads check ownership. The model receives order facts without shipping address or payment snapshots. | **Keep.** The backend supplies identity and verifies each subject. The seeded selector is suitable only for demo data. |
| Order selection | Resolve a supplied number within the customer's orders, use the linked order or select the only order. Ask when ambiguous. Reject a different order in an order-linked chat. | **Extract.** Share resolution between the agent and structured actions. Preserve one order and one active issue per linked case. |
| General lookup or policy eligibility | The plan's issue label affects whether act can write a ticket. | **Separate.** A read for return eligibility stays read-only. Tracking a shipment or checking a refund through support assesses the relevant promise. Never open a case for a different overdue subject discovered along the way. |
| Delivery status | Commerce computes overdue flags from the clock and recorded promises. A parcel uses its own date first, then the order date. The workflow considers both order and parcel flags. | **Keep and scope.** Verify the relevant parcel or order. No delay ticket before the deadline, for a missing promise or for a delivered or cancelled order. Never invent a revised date. |
| Pending refund | Only pending or processing refunds with a past recorded promise qualify. | **Keep.** Verify the specific refund. A ticket never proves refund approval, completion or movement of funds. |
| More than one affected record | The workflow can select the first late shipment or overdue refund. | **Clarify in Phase 1.** Match the requested item or reference first. If multiple subjects still fit, ask which one before a write. This is a proposed ambiguity rule. |
| Missing item | Ask which item is missing. Check its parcel and explain separate delivery when still in transit. | **Keep.** For an already delivered parcel, ask for relevant checks. Preserve the affected item through short replies. A correction invalidates the earlier confirmation. |
| Policy answers | A policy plan requires a supported answer and valid retrieved chunk IDs. No evidence leads to an unknown answer with a human offer. | **Extend.** Use current, approved FAQs with citations or retrieve current evidence. Clarify low-concern uncertainty first. A matching source ID alone does not prove a claim. |
| Messages and evidence | Redact payment secrets and screen current input, history, summaries and retrieved passages. | **Keep.** Only trusted application logic supplies tool guidance. Check a pending support question before routing a short reply such as “Yes” locally. |

Sources include [order resolution and support decisions](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L104), [commerce calculations](../ecommerce/backend/src/ecommerce_api/commerce/service.py#L65), [tool validation](../ecommerce/backend/src/ecommerce_api/ai/tools.py#L173) and [independent support checks](../support/backend/src/support_api/service.py#L403).

## 2. Ticket and escalation decisions

| Situation | V1 | V2 decision |
|---|---|---|
| Ordinary verified delay | Create or reuse a ticket and immediately offer Wait or Connect. | **Change.** The backend performs the mandatory write and returns its actual outcome. Communicate the ticket number, current status and response deadline. Keep Connect hidden by default. |
| Same request replayed | Message IDs, operation keys and conversation versions protect writes. | **Keep.** Replaying an operation must produce one case and one corresponding action. |
| Further contact about the same issue | Reuse the linked or matching case. A resolved case can reopen with a fresh deadline. | **Keep.** No duplicate case and no extension on a retry or ordinary follow-up. Reopen only for a legitimate follow-up about the same issue. |
| No update yet, within response window | Linked delay cases can receive another immediate offer. | **Change.** Show status and time remaining. Keep the ordinary support conversation usable. No new ticket or unsolicited Connect button. |
| Support merely claims a ticket | The ticket enters review. The operator can work without starting live chat. | **Keep.** A status change, internal event or automated acknowledgement does not count as a substantive customer update or restart the deadline. |
| Public investigation update | An operator update can switch a non-human conversation into read-only follow-up. | **Change for AI-managed cases.** Notify the customer and make progress visible to the assistant. Keep asynchronous ticket work distinct from an accepted handoff. |
| Response deadline missed with no meaningful update | The ticket answer mentions the missed deadline but offers a choice both before and after expiry. | **Change.** Enable Continue waiting and Connect. Explain the missed promise without inventing another one. Refresh eligibility on revisit and before accepting the action. Expiry alone never queues a human. |
| Confirmed missing item or disputed delivery after checks | The workflow can hand off immediately after a confirmation or a human request. | **Change.** Enable immediate support for the confirmed serious issue and create or reuse the case. A troubleshooting confirmation alone is not consent to connect. Honor an explicit request already made for that case. |
| High-concern unresolved issue or suspected payment fraud | No unified severity and resolution decision. | **Add.** Allow immediate escalation after backend assessment. An agent recommendation or a low confidence score alone cannot authorize handoff. Never ask for payment credentials. |
| First request for a person | A generic request can produce an immediate Wait or Connect offer. | **Change.** First understand the problem and help where appropriate. For an existing ticket, explain the response window and let the customer choose. An explicit request is distinct from showing a default button. |
| Customer insists or refuses further waiting | A prior offer or wait choice helps the workflow interpret insistence. | **Keep and extend.** Honor a clear refusal after the waiting explanation even when the ordinary button was hidden. Do not repeat the prompt or require the word “human”. |
| Queue, timeout or operator assignment | Support can create a case if none exists. Queuing stops AI replies. Timeout keeps the case for follow-up. One live operator slot exists. | **Keep.** Use the same case, pass verified facts and checks, suppress stale replies and distinguish queued from connected. A timeout must not create another request. |

### Three clocks to keep separate

| Clock | Authority | Result |
|---|---|---|
| Delivery or refund promise | Order, parcel or refund record | Assess whether the specific support operation requires a ticket. |
| Ticket response | Stored `response_due_at`. Default window is 24 hours on creation or reopening. | Check for a substantive update and escalation eligibility. Reuse the stored timestamp on subsequent reads. |
| Live agent wait | Handoff `wait_expires_at`. Default wait is 180 seconds from queuing. | If no operator accepts, persist a single timeout and keep the case for asynchronous follow-up. |

These are [configuration defaults](../support/backend/src/support_api/config.py#L30). Use actual records at runtime. See [ticket creation and reuse](../support/backend/src/support_api/service.py#L503), [operator updates](../support/backend/src/support_api/service.py#L747) and [live timeout](../support/backend/src/support_api/service.py#L168).

## 3. Implementation gaps to close

1. **The server must enforce the same choice as the UI.** [Chat controls](../ecommerce/frontend/chat.js#L46) rely on an offered flag. [Support choose](../support/backend/src/support_api/service.py#L679) forwards Connect to [request_handoff](../support/backend/src/support_api/service.py#L600) without a response-window eligibility check. Apply one eligibility decision to the button, the direct request and the agent tool. Recheck the latest case before committing a new handoff.
2. **Track meaningful progress separately from ticket status.** V1 records public notes and review events. Phase 2 needs a consistent way to identify substantive progress, a verified outcome or a concrete next step. A proposed approach is to classify the operator's customer-visible update explicitly. Do not infer progress from the newest event timestamp. No automatic replacement deadline has been agreed after a substantive update.
3. **Keep ticket-only chats usable.** [Customer message admission](../support/backend/src/support_api/service.py#L308) permits only AI and human modes. A public operator note on a ticket without a handoff should preserve AI conversation access. Keep read-only follow-up for the existing post-handoff lifecycle.
4. **Check all paths that offer a human.** In addition to delay tickets, [unsupported answers](../ecommerce/backend/src/ecommerce_api/ai/workflow.py#L391) and [guard or model failures](../ecommerce/backend/src/ecommerce_api/ai/service.py#L31) can offer Connect today. Keep saved messages, safe retries and self-service available. Apply the same severity and insistence rules to these paths.

## 4. Regression coverage to carry forward

| Existing tests | Preserve | Add or revise when implementing V2 |
|---|---|---|
| [Workflow](../ecommerce/backend/tests/test_ai_workflow.py#L247) | Deadline verification, case isolation, split parcels, short replies and citation validation. | Separate ordinary ticket creation from an explicit request. Test hidden Connect before expiry, overdue choice, fresh consent and no unrelated ticket on a policy lookup. |
| [Support API](../support/backend/tests/test_support.py#L129) | Deduplication, source validation, live timeout, manual review, resolution, reopening and notifications. | Exercise direct Connect before eligibility, unchanged SLA after claim, substantive updates, deadline boundaries and waiting refusal with the button hidden. |
| [Turn service](../ecommerce/backend/tests/test_ai_service.py#L166) | Replay safety, checkpoint continuity and suppression of late replies. | Replace blanket failure offers with the agreed recovery and escalation rules. |
| [Memory](../ecommerce/backend/tests/test_memory.py#L223) and [guardrails](../ecommerce/backend/tests/test_guardrails.py#L134) | Scope resets, correction provenance, payment privacy and screening before tool use. | Preserve pending work through local replies and structured actions. Refresh eligibility from live case data instead of a summary. |

The [baseline](phase-0-performance.md) lists which suites actually ran. The V2 cases above are future checks, not measured outcomes.
