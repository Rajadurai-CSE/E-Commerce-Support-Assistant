# Still — Integration contract for the remaining Phase 1 implementation

This contract is shared by the commerce, support, frontend, and AI implementation owners. Work remains local. Both backends run independently; all customer-facing support is relayed by e-commerce. Support exposes the public default-operator interface. No new authentication or database role provisioning is required.

## Ownership

- Commerce owner: `ecommerce_api/commerce/`, its checkout revision `0002_checkout`, and commerce tests (except foundation/HTTP preview). Expand to **30 products across 8 categories**, with useful review source data, without replacing original seeded records.
- Support owner: all `support/backend/` source/config/migrations/tests. Do not edit root manifests, ecommerce source, or frontend files.
- Frontend owner: all `ecommerce/frontend/` and `support/frontend/` files. No backend files. Two understandable vanilla-JS applications; small modules for API, rendering, chat/cart, and UI state. Local code-native SVG product visuals are acceptable and avoid external image dependencies.
- Coordinator: e-commerce main/config, AI/retrieval/support client, root manifests, test coordination, AI migration `0003_knowledge`, environment provisioning, integration, and final documentation. No live credentials printed or committed.

Each owner must report any contract change immediately. Keep source files understandable; avoid abstraction layers that have only one trivial use. Never use SQLite or persistent JSON files for business data. API errors use `detail: {code, message}`; validation errors may use FastAPI's normal 422 list.

## Existing commerce reads

Preserve the current customer/product/seller/order/profile read contracts in Swagger. Pagination: `{items, total, limit, offset}`. Price fields are integer minor units, currency INR. Add product search `q` and sort `name|price_asc|price_desc|rating`; preserve category/color/fit filters. `GET /api/v1/products?limit=100` can supply catalog filter options to the UI.

Checkout: `POST /api/v1/customers/{customer_id}/orders`, header `Idempotency-Key: UUID`, JSON `{shipping_address_id, payment_method_id, items:[{product_id,quantity}]}`. Returns existing OrderDetail shape (201 created, 200 replay). Validate 1–25 unique products, quantities 1–10, profile ownership, active products, one currency; calculate prices server-side. Store request key/fingerprint on orders in revision 0002; different payload with same key returns 409. Transactions must persist order plus purchased-line snapshots and payment/address snapshots. New orders are processing with simulated payment and a sourced demo promise, no invented carrier shipment. Checkout retries must not create duplicate purchases.

## Common support response shapes

Message: `{id, sequence, sender_type, content, citations:[], created_at}` with sender_type `customer|assistant|agent|system`. Source citations may include `{document_id,chunk_id,title,reference}`.

ConversationView: `{id,customer_id,order_id,issue_type,ticket_id,handoff_id,confirmation_id,confirmation_question,confirmation_action,mode,version,escalation_choice,escalation_eligible,escalation_reason,request_state,response_status,response_due_at,can_send_message,wait_expires_at,messages:[]}`. Nullable references are null; modes `ai|waiting_for_human|follow_up|human|closed`. Messages are ordered by sequence. The View includes full history for the small demo.

TicketView: `{id,ticket_number,customer_id,order_id,issue_type,title,description,status,response_due_at,response_status,remaining_minutes,progress_at,progress_summary,claimed_at,created_at,updated_at,conversation_id,events:[]}`. Status `open|in_review|resolved`. Detail may include `conversation: ConversationView|null`. Public customer events exclude internal notes. Events include `{id,event_type,summary,created_at}`.

Lists use `{items,total,limit,offset}`. Notification polling may instead return `{items,next_cursor}`; notification includes `{id,sequence,type,text,ticket_id,conversation_id,read_at,created_at}`.

## Customer support APIs (implemented by support, relayed by e-commerce)

- `POST /api/v1/customers/{customer_id}/conversations` body `{order_id:null|UUID,issue_type:null|string}` → ConversationView. Reuse a pending conversation for the same case; do not unlock it by creating another.
- `GET /api/v1/customers/{customer_id}/conversations` → Page[ConversationView].
- `GET /api/v1/customers/{customer_id}/conversations/{conversation_id}` → ConversationView.
- `POST /api/v1/customers/{customer_id}/conversations/{conversation_id}/clear` accepts `{expected_version:int}` and returns an empty ConversationView with a fresh ID. Only eligible general AI chats expose a positive `general_chat_retention_hours` in ConversationView. Other chats return null for this field. A protected chat or stale version returns 409. Expired chats return 410 until removed, then 404. See [general chat retention](memory.md#general-chat-retention).
- `POST /api/v1/customers/{customer_id}/conversations/{conversation_id}/messages` accepts `{content,client_message_id:UUID}`. Support stores or reuses the message and indicates whether new text replaced a confirmation. Commerce returns the final ConversationView. Human mode saves without AI. Waiting, follow-up and closed modes reject submissions.
- `POST /api/v1/customers/{customer_id}/conversations/{conversation_id}/actions` is a Commerce endpoint. Send `{action,request_id:UUID,expected_version:int,subject_id?:UUID}`. Choose `details`, `tracking`, `refund`, `missing_item` or `ticket`. It returns ConversationView. Support checks the version and pending verification when saving the server-generated message. See [Phases 6–10](phases-6-10.md) for subject selection and ticket effects.
- `POST /api/v1/customers/{customer_id}/conversations/{conversation_id}/choice` body `{choice,request_id:UUID,confirmation_id?:UUID,handoff_id?:UUID}` → ConversationView. Support rechecks eligibility and returns 409 for an unavailable choice. Connect queues a request and locks input. Wait keeps AI chat available. Use `confirm` or `decline` with the pending confirmation ID. Use `cancel`, `keep_waiting` or `ticket` with the active handoff ID. The last two require a timeout. See [Phase 2](phase-2-ticket-escalation.md).
- `GET /api/v1/customers/{customer_id}/tickets` → Page[TicketView].
- `GET /api/v1/customers/{customer_id}/tickets/{ticket_id}` → TicketView.
- `POST /api/v1/customers/{customer_id}/tickets/{ticket_id}/reopen` body `{request_id:UUID}` → ConversationView in AI mode, retaining the case and past messages.
- `GET /api/v1/customers/{customer_id}/notifications?after=0` → saved notification changes.
- `POST /api/v1/customers/{customer_id}/notifications/{notification_id}/read` → notification or success object.

All routes validate their customer references. E-commerce's plain existing order/customer read endpoints are suitable for support-side ownership validation and must never recursively invoke AI/support.

## Support internal actions (coordinator AI client calls these)

- `POST /api/v1/internal/conversations/{id}/context` body `{customer_id,order_id,issue_type,expected_version}` → ConversationView. Enforce one order/issue once a case is linked. The caller cannot set eligibility.
- `POST /api/v1/internal/general-chat-cleanup` removes a batch of expired transcripts and returns pending conversation IDs. After deleting the corresponding AI data, Commerce posts `{completed:[UUID]}` to `/api/v1/internal/general-chat-cleanup/complete`. Both operations tolerate retries.
- `POST /api/v1/internal/conversations/{id}/assistant` body `{customer_id,content,citations:[],client_message_id:UUID,expected_version}` → ConversationView. Reject stale version/non-AI ownership; retries with the same message ID return the original result before changing anything.
- `POST /api/v1/internal/tickets` body `{customer_id,conversation_id,order_id,issue_type,subject_kind,shipment_id:null|UUID,order_item_id:null|UUID,refund_id:null|UUID,title,description,operation_key:UUID,source_message_id?:UUID,expected_version}` → `{ticket:TicketView,action:"created"|"reused"|"reopened",conversation:ConversationView}`. Reports needing confirmation return `{action:"verify",conversation}` first. Dedupe by subject and issue, replay by operation key, reopen a resolved linked case. The backend validates scope and safe deadlines; it must not trust LLM-generated record ownership. Issue-specific subjects are order/shipment/order_item/refund/general.
- `POST /api/v1/internal/handoffs` body `{customer_id,conversation_id,reason,summary,source_message_id:UUID,operation_key:UUID,expected_version}` → ConversationView. Propose live assistance against the current customer message. A customer confirmation queues a handoff with an optional link to an existing ticket.

expected_version is optimistic state protection; a successful mutation returns the new version for subsequent actions. No late AI response may appear after human ownership. A human choice/handoff status is a backend-authored system message, without another model call.

## Public operator APIs (support frontend only)

- `GET /api/v1/handoffs` lists queued and assigned requests. `GET /api/v1/handoffs/{id}` includes the conversation and verified checks.
- `POST /api/v1/handoffs/{id}/live`, `/updates` and `/end-live` accept a request ID. Updates also require content. The ID in the path is the handoff ID.
- `GET /api/v1/tickets?status=...` → Page[TicketView].
- `GET /api/v1/tickets/{id}` → TicketView with conversation if available.
- `GET /api/v1/conversations/{id}` → ConversationView.
- `POST /api/v1/tickets/{id}/claim` body `{request_id:UUID}` → TicketView. Manual investigation, not automatic live chat.
- `POST /api/v1/tickets/{id}/live` body `{request_id:UUID}` → TicketView. Accept a queued request and enable customer input. A missing request or busy live slot returns 409.
- `POST /api/v1/tickets/{id}/updates` body `{content,request_id:UUID,meaningful?:bool,urgent?:bool}` → TicketView. Save a public reply and notification. Both flags default to false. Meaningful progress satisfies the first response commitment. Urgent review enables an offer of human help.
- `POST /api/v1/tickets/{id}/end-live` body `{request_id:UUID}` → TicketView. Release the slot and return the linked conversation to AI mode.
- `POST /api/v1/tickets/{id}/resolve` body `{resolution,request_id:UUID}` → TicketView. Save resolution/notification, end active handoff, close conversation.

No support login. One seeded default operator, one live conversation globally; manual review can cover multiple tickets. Server-owned deadline defaults to 180 seconds (`SUPPORT_LIVE_WAIT_SECONDS`). Expiry evaluated on reads/actions survives browser closure and emits one timeout update while keeping the same request/case. No real callback/SMS/email.

## Frontend behavior

E-commerce root `/` is the storefront; service info moves to `/api/v1`. Customer dropdown, catalog filters/search/sort, actual product details/reviews, in-memory customer-scoped bag, dummy checkout, order list/detail, embedded chat, ticket list and notifications. Customer support calls only e-commerce `/api/v1` routes, never the support host directly. Request/response errors must be visible, no fake checkout or AI success states. Waiting/follow_up composer stays disabled and shows actual server status/deadline. Human replies use the same widget. Poll only saved changes (no model calls for polling).

Support root `/` is a clean default operator workspace. Ticket queue with status filters, selected case/history, manual claim/live/end-live, public update and resolution forms. Poll persisted state; no sign-in, automatic assignment, or fabricated metrics.

Each backend mounts its project's frontend assets at `/assets`. No npm build or framework is required. Use small ES modules and local SVG assets. All user/model content must be rendered as text, not unsanitized HTML.

## Verification / coordination

Coordinator owns root `--postgres` pytest option. Do not register a duplicate option in package conftests. Integration tests use actual PostgreSQL and rollback fixtures; no source database reset/drop. Do not provision new DB roles (earlier declined). A coordinator will apply reviewed commerce/support migrations, seed data, and run final checks. Owners may generate code/migrations but should not independently install packages or change the shared uv environment while another installation is running.
