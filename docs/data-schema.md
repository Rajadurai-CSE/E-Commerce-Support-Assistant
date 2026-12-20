# Still — Implemented database overview

The current schema uses PostgreSQL with **16 commerce-owned application tables** and **7 support-owned application tables**. The commerce total includes four AI/retrieval tables after migration `0004_hybrid`. Four additional LangGraph framework tables and each application's Alembic version table are infrastructure, excluded from the 23 application-table count.

This replaces the earlier field-planning draft. Actual [commerce models](../ecommerce/backend/src/ecommerce_api/commerce/models.py), [knowledge models](../ecommerce/backend/src/ecommerce_api/knowledge/models.py), [AI models](../ecommerce/backend/src/ecommerce_api/ai/models.py), [support models](../support/backend/src/support_api/models.py), and migrations are authoritative for fields/constraints. [API contracts](api-contracts.md) define public response shapes.

Each backend queries its own schema. Support stores external commerce UUIDs and validates them through HTTP; there are no cross-project database foreign keys. Database-role provisioning was declined, so application ownership is not a claim of restricted local PostgreSQL credentials.

## Commerce: customers, catalog, purchases

```mermaid
erDiagram
    customers ||--o{ customer_addresses : saves
    customers ||--o{ customer_payment_methods : saves
    customers ||--o{ orders : places
    sellers ||--o{ products : sells
    products ||--o{ product_reviews : receives
    customers ||--o{ product_reviews : writes
    orders ||--|{ order_items : contains
    products ||--o{ order_items : purchased_as
    orders ||--o{ shipments : dispatched_in
    shipments ||--|{ shipment_items : allocates
    order_items ||--o{ shipment_items : packed_in
    shipments ||--o{ shipment_events : records
    orders ||--o{ refunds : tracks
    order_items |o--o{ refunds : may_reference
    policy_documents ||--|{ policy_chunks : contains
    policy_chunks ||--o{ policy_chunk_embeddings : embeds
```

| Table in `commerce` | Purpose |
| --- | --- |
| `customers` | Sample customer identity, USID, display name; selected in the storefront without authentication. |
| `customer_addresses` | Saved sample addresses, labels/default choice, recipient and location details. |
| `customer_payment_methods` | Display-only payment profiles, dummy last four digits/expiry or cash-on-delivery. No actual card number/CVV/payment execution. |
| `sellers` | Seller identity, aggregate rating and number of ratings; unrated sellers remain distinguishable. |
| `products` | Catalog SKU, seller, category, description, integer price/currency, active flag, structured attributes such as color/fit/size/material. |
| `product_reviews` | Customer/product-linked stars and review text; optional purchased-line reference establishes verified-purchase provenance. Product rating summaries derive from these reviews. |
| `orders` | Customer, status, payment state, total, delivery promise, checkout retry key/fingerprint, and immutable address/payment snapshots. Checkout does not have a separate table. |
| `order_items` | Purchased quantities and purchase-time SKU/title/attributes/unit-price snapshots, preserving what was actually bought. |
| `shipments` | Per-order parcels, carrier/tracking, status, promise, shipping/delivery times. A new checkout need not have a shipment yet. |
| `shipment_items` | Composite link allocating purchased item quantities to parcels; supports split shipments. |
| `shipment_events` | Ordered carrier/source events with time, description, and location. |
| `refunds` | Owned order/optional line, amount, pending/processing/completed/failed status, verified promise/completion times, reference. Read-only to AI. |
| `policy_documents` | Full authored source, key/title/topic, hash/version, effective interval, optional seller scope, source path. Changed sources append a version rather than overwrite history. |
| `policy_chunks` | Passages capped at 2,000 characters on ingestion, source/chunk identifiers, section/subchunk indexes and heading path. Retains generated English `tsvector` and GIN index for the FTS baseline. |
| `policy_chunk_embeddings` | Durable 384-dimensional `REAL[]` embeddings with model/revision/preprocessing identity and exact input hash. FAISS performs similarity search in memory. |
| `ai_runs` | Input/conversation references, provider/model/workflow version, outcome/timing, tool steps, token counters, and safe error category. References to support records are external UUIDs. |

Source product/profile rows can change later without rewriting saved purchase snapshots. Reviews and seller ratings prepare Phase 2 product understanding; no AI recommendation/review-analysis workflow is claimed in Phase 1.

## Support: conversations and human cases

```mermaid
erDiagram
    agents |o--o{ tickets : reviews
    tickets |o--o{ conversations : links
    conversations ||--o{ messages : contains
    agents |o--o{ messages : authors
    tickets ||--o{ ticket_events : records
    tickets |o--o{ handoffs : contextualizes
    conversations ||--o{ handoffs : queues
    agents |o--o{ handoffs : handles
    conversations |o--o{ notifications : updates
    tickets |o--o{ notifications : updates
    messages |o--o{ notifications : signals
```

| Table in `support` | Purpose |
| --- | --- |
| `agents` | One seeded default operator identity/availability. Public workspace, no login or multi-operator routing. |
| `tickets` | Persistent case, customer/order/subject references, issue/title/description, status, response commitment, manual claimant, version, and saved commerce context. Active-case subject uniqueness prevents duplicate open cases. |
| `conversations` | Customer/order/issue scope, optional ticket, current input/ownership mode, Wait/Connect choice, close time, optimistic version. Shared public history belongs to support. |
| `messages` | Ordered customer/assistant/operator/system messages, stable client retry IDs, citations. Unique per-conversation sequence/retry keys. |
| `ticket_events` | Case action/history, actor, customer/internal visibility, summary/details, unique operation key. Public reads filter internal events. |
| `handoffs` | Same-case human request, reason/summary/checks, queue/deadline/timeout/assignment/end times, operation key. Active-request indexes and a global unique assigned slot enforce one live conversation. |
| `notifications` | Customer-scoped ordered update indicator, linked message/case/conversation, read time, unique deduplication key. Actual message/event remains the source of content/history. |

Ticket lifecycle: **open → in_review → resolved**, with a related follow-up reopening the same ticket. Conversation modes: **ai, waiting_for_human, follow_up, human, closed**. Customer input is allowed only in AI/live-human modes. Handoff lifecycle: **queued → assigned → completed/cancelled**. Picking a ticket for review is separate from starting live chat.

Waiting deadlines are persisted, default to 180 seconds, and are evaluated on backend reads/actions. Timeout retains the queued case and disables repeated customer messages; it does not assign a human or create a duplicate ticket. Notifications are in-app only.

## Workflow infrastructure and conventions

`ecommerce-db knowledge` explicitly initializes commerce-owned LangGraph tables: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, and `checkpoint_migrations`. These hold execution state, not authoritative support ownership. Separate Alembic version tables track each project's migrations. API startup does not create these tables.

- UUID application identifiers; `shipment_items` uses its shipment/item composite key. Framework keys follow LangGraph's own schema.
- Timezone-aware timestamps, UTC API values, viewer-local display. Stored source promises remain stable across seed reruns.
- Integer minor currency units plus currency code; no floating-point monetary calculations.
- Sample addresses and dummy payment profiles only. Real credentials belong in ignored `.env` files, not database demo profiles or model context.
- Owned foreign keys, uniqueness/check constraints, transactional service checks, retry keys, and optimistic versions protect record scope and transitions.
- Retrieval uses scoped BM25 + CPU FAISS, rank fusion and cross-encoder reranking. PostgreSQL numeric arrays persist embeddings without a server extension. See [retrieval setup](retrieval.md).

Run [explicit setup](../README.md#local-setup) to migrate/seed. No database reset or role creation is part of that setup. PostgreSQL tests use rollback-isolated fixtures; support integration tests also create/drop an isolated temporary test schema rather than modifying live support records.
