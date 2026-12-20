# Still — Local portfolio demo guide

Demonstrate grounded support actions and the customer-to-human lifecycle using two tabs: storefront on port 8000 and operator workspace on port 8001. All commerce/carrier/profile data is sample.

## Prepare and start

Configure the two ignored `.env` files as described in [README.md](../README.md#local-setup). Keep the Google API key only in e-commerce. PostgreSQL must be running and the existing local database available.

```powershell
uv sync --locked --all-packages
uv run --locked --all-packages python scripts/setup_demo.py
uv run --locked --all-packages python scripts/run_demo.py
```

Setup upgrades/seeds each application's schema, ingests policies, and initializes checkpoints. It preserves existing cases, orders, and policy history; it neither resets the database nor calls Google. The launcher checks ports and loads separate application environments. Ctrl+C stops only its own servers.

Open [the storefront](http://127.0.0.1:8000/) and [support workspace](http://127.0.0.1:8001/). Each `/docs` page exposes API documentation; `/api/v1/ready` checks that application's database/schema. Liveness alone does not verify model availability.

## Storefront walkthrough

1. Choose Aarav. Browse the catalog, filter/sort, and open a product to see reviews and seller ratings.
2. Add a product, choose a sample saved address/payment method, and place an order. Show the persisted order and purchase-time snapshots. No money is charged or carrier scan invented.
3. Inspect seeded orders with shipments/refunds. Switch to Maya to show customer-scoped orders and a separate bag.
4. Return to Aarav and open Ask STILL. All AI/human support stays inside this widget.

## Suggested questions

| Demonstration | Order/context | Message | Expected behavior |
| --- | --- | --- | --- |
| Direct reply | General question | `How are you?` | Model-generated social reply without document retrieval or business tools. |
| Acknowledgement | After a policy answer | `ok` | Brief social reply without repeating retrieval or offering a handoff. |
| Mixed greeting/question | General question | `Hi, what is the return policy for clothing?` | Treat the policy question as substantive; retrieve evidence and cite sources. |
| Policy RAG | General question | `What is the return policy for clothing?` | Retrieve authored passages; supported answer cites sources. |
| Missing evidence | General question | `What is the international return pickup fee?` | Acknowledge undocumented information instead of inventing a fee. |
| Order lookup | Selected order | `Where is my order?` | Read owned order/shipment records and report actual status. |
| Order list | General question | `Which orders do I have?` | List recent order numbers for the current customer without opening a case. |
| Late delivery | Aarav / DEMO-1002 | `My delivery is late. Can you check it?` | Verify the missed promise, show the ticket number and response deadline, and open View ticket. Connect stays hidden. |
| Pending refund | Aarav / DEMO-1003 | `My refund is still pending. What is happening?` | Verify refund status/deadline and create/reuse a case without issuing money. |
| Delivery dispute | Aarav / DEMO-1004 | `It says delivered, but I did not receive my shoes.` | Check delivery details. Confirming the checks creates a case and enables Connect. |
| Split shipment | Aarav / DEMO-1005 | `My jeans were not in the box.` | Check item-to-parcel allocation before calling an expected second parcel missing. |
| Missing item | Aarav / DEMO-1007 | `My tote bag is missing from the delivered box.` | Verify the item and parcel. Confirming the checks enables a choice of live support. |

Use the order selector or an order's Get help button. One conversation represents one order and one issue. Short follow-ups such as `Yes, I checked those places` should refer to the assistant's actual preceding question.

Seed dates are anchored on first insertion and preserved on repeat setup. Initially future delivery promises can become overdue as time passes; inspect displayed dates. Existing support cases are also preserved, so repeating a scenario can reuse or reopen its ticket.

## Human support in the same widget

1. Trigger a verified delay. Show the saved case in customer Support tickets and the operator queue. Its initial status is open, not automatically being reviewed.
2. Ask `Can I speak to a person?` on the linked ticket. The assistant explains the response window. Choose Connect to an agent. Customer input pauses until an operator accepts. See [Phase 2](phase-2-ticket-escalation.md) for the deadline and priority rules.
3. In the support tab, open the case and Pick for review. A claim keeps the original deadline. Mark public progress only when the reply contains investigation findings, an outcome or a concrete next step.
4. Start live chat. Send a customer message, then post a public operator reply. Both appear in the original customer widget; human-mode messages bypass the model.
5. Continue as ticket to release the live slot and investigate asynchronously. Customer input pauses, but operator updates still appear in the ticket/conversation and in-app notifications.
6. Enter a resolution and mark resolved. Use Follow up on the customer's resolved ticket to reopen the same case with its history.

The backend allows one live conversation globally. A second simultaneous live start returns a conflict. There is no automatic operator routing or additional operator identity.

## Timeout and offline updates

Connect and leave the request unclaimed. `SUPPORT_LIVE_WAIT_SECONDS` defaults to 180 seconds. Reads/actions evaluate and persist expiry, so closing the browser does not reset it. The same case remains saved for follow-up with a persisted timeout update. There is no real callback, SMS, or email.

To shorten a demonstration, change this support setting before starting the servers. Only new waiting deadlines use the new value; refreshing an existing request does not move its deadline. Restore the desired value afterward.

## Engineering review

- [Workflow](../ecommerce/backend/src/ecommerce_api/ai/workflow.py): model-directed social replies end immediately; support plans follow analyze → evidence → support rules → answer, bounded by LangGraph. Validated JSON plans use deterministic tool dispatch, with ownership/deadline checks outside the model.
- The [tool registry](phase-3-agent-tools.md) exposes order listing, order details and policy search. Ticket reads and human handoffs depend on case state. The backend manages required ticket writes.
- [Retrieval](../ecommerce/backend/src/ecommerce_api/knowledge/service.py): authored sections, source hashes/versions, current-time/seller scoping, PostgreSQL lexical ranking, persisted citations. No embeddings or semantic-search claim in Phase 1.
- [AI turn service](../ecommerce/backend/src/ecommerce_api/ai/service.py): durable checkpoints/run records, tool steps/token usage/error categories, retry and stale-publication protection.
- [Support service](../support/backend/src/support_api/service.py): persistent cases, retry-safe actions, one live slot, waiting locks, resolution/reopen, and notifications.
- [API contract](api-contracts.md): service ownership. The customer browser never needs the support URL.

PostgreSQL stores business state/checkpoints. The browser bag is intentionally in-memory, customer-scoped, and cleared on page reload. User/model text is rendered through textContent, not raw HTML.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Occupied port | Stop your previous server or pass `--commerce-port 8100 --support-port 8101`. The launcher never kills unrelated programs. |
| Readiness 503/catalog fails | Check PostgreSQL, database credentials, both `.env` files, and explicit setup completion. |
| Storefront works/chat cannot open | Check support is running and backend URLs use matching ports. Launcher alternate ports are handled automatically. |
| AI reports usage limit/provider failure | Follow `logs/ecommerce.log` using `Get-Content logs/ecommerce.log -Tail 50 -Wait`. Inspect `gemini.request_failed` for the error category and redacted provider message, or `gemini.response_received` for response text and finish/block reasons. See [logging configuration](../README.md#logs-and-gemini-responses). A greeting alone does not verify live AI. |
| Customer input disabled | Read the actual mode: waiting/follow-up/closed deliberately lock input. Start live chat or follow up on a resolved case. |
| Old ticket reused | Expected deduplication. Inspect history/status; setup deliberately preserves cases. |

Use the [verification commands](../README.md#verify) to distinguish deterministic workflow tests, actual PostgreSQL checks, and live-provider/browser observations. Controlled model tests are not proof of account quota or a real generated answer.
