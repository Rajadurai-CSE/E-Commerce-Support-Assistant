# Architecture 2 · Tickets and live support

Gemini selects one action. The [support service](../support/backend/src/support_api/service.py) validates it against the customer, conversation version and current commerce records.

| Situation | Outcome |
|---|---|
| Tracking, policy or normal refund status | Read the evidence and answer. A read alone never creates a ticket. |
| Missed delivery or pending refund promise | Request a ticket after reading the order. Support checks the actual subject and deadline, then creates, reuses or reopens a ticket. |
| Missing, damaged or incorrect product | Select a delivered item and confirm the report to open a ticket. A separate parcel still in transit stays on the tracking path. |
| Duplicate payment | Confirm a report against a simulated paid order. Support investigates the claim. The demo has no real payment ledger. |
| Suspected fraud or account compromise | Offer immediate live assistance, including when no order is linked. |
| Unauthorized order or delivered but missing parcel | Check the selected order and delivery when applicable. Confirm the report to join the live queue. |
| Explicit live request or insistence | Offer live support. The customer confirms before joining. |
| Overdue ticket or operator flags urgency | The customer may keep waiting or connect using the existing ticket. |

## Confirmation

Support stores the proposed action and a random confirmation ID against the conversation and selected order. It returns a fixed verification question. Only the current customer choice can commit the action. A new message cancels the pending choice. Typed text and model-provided flags cannot authorize it. Support checks the records again at confirmation.

## Operator workflow

Open **Tickets** to pick a case for review. The default response window is 24 hours. Only a meaningful update satisfies the initial response commitment. Repeated enquiries preserve the deadline.

Open **Live** to inspect a queued conversation, start a chat, post replies and end the session. At most one operator chat can be active. A standalone conversation closes when ended. A conversation linked to a ticket returns to AI mode.

Waiting pauses customer input. After 180 seconds by default, the customer can keep waiting, switch to asynchronous follow-up or cancel. Switching cancels the queued handoff and creates or reuses the ticket in one transaction. Operator assignment and customer choices use the same transaction lock.

## Upgrade

Run these commands from the repository root.

```powershell
uv run --locked --all-packages --env-file support/backend/.env support-db upgrade
uv run --locked --all-packages --env-file support/backend/.env support-db check
```

Restart both services and refresh both pages. Migration 0003_direct_handoff allows a null handoff ticket ID and adds conversation verification state. Existing links remain intact. Downgrading to a mandatory ticket ID will fail if standalone handoffs exist.

See [tool contracts](phase-3-agent-tools.md), [the agent loop](phase-4-agent.md) and [HTTP routes](api-contracts.md).
