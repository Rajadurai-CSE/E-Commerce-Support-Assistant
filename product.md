# Still — E-Commerce AI Support Assistant — Product Brief

Status: Phase 1 storefront, checkout, support workflows, simple policy RAG, and embedded AI/human interfaces are implemented and verified locally. See [MODULES.md](MODULES.md) and [verification results](docs/verification.md), including provider limitations. Local PostgreSQL is selected first, Supabase later. Retrieval uses native PostgreSQL full-text search with no embeddings; pgvector is an optional later enhancement. The configurable default is Google-hosted `gemma-4-31b-it` through LangChain; live cited answers and automatic ticket creation were verified.

Implementation modules and verification: [MODULES.md](MODULES.md). The user authorized completing Phase 1 without intermediate review pauses. Python package/environment management uses uv throughout.

Latest hosting decision: use local Windows PostgreSQL for development first, then move to Supabase later. This supersedes earlier hosted-first recommendations below. See [local setup](docs/local-postgres.md).

Detailed planning documents: [architecture and module ownership](docs/architecture.md) and [proposed data schema](docs/data-schema.md).

The [backend overview](docs/backend-overview.md) illustrates the two-project integration, request lifecycle, and implemented stack. The [demo guide](docs/demo-guide.md) provides the local walkthrough.

## 1. Product purpose

Build an e-commerce platform named Still with an AI customer support assistant. The store provides realistic context; the main portfolio feature is an assistant that retrieves relevant information, answers grounded questions, creates support tickets, and hands conversations to human agents.

The project should demonstrate AI engineering through document retrieval, structured tool use, conversation state, reliable support workflows, human handoff, and scenario-based evaluation.

## 2. Scope

### First version: common customer queries

- Order details and shipment tracking.
- Delivery and refund policy explanations.
- Overdue deliveries and pending refunds.
- Orders marked delivered but not received.
- Items missing from a delivered box.
- Automatic ticket creation for missed delivery/refund promises.
- Human support through an agent portal, including queued follow-up and in-app notifications.

The commerce data model also includes product reviews, structured product attributes, seller rating summaries, sample customer addresses, and saved dummy payment methods. Reviews prepare Phase 2; review-based AI recommendations and analysis remain outside Phase 1.

The assistant can read information and perform support actions. It cannot issue refunds, cancel orders, change shipment details, authorize replacements, or execute payment actions.

### Outside the first version

- Product discovery, review analysis, durability questions, and product comparisons. These belong to the later product-understanding layer.
- Production authentication, payment processing, and integrations with real couriers or refund systems.
- Actual telephone callbacks, SMS, and email delivery. Follow-up happens inside the software.
- Mandatory photo uploads or AI image analysis. Photos were discussed as a possible check, not a confirmed implementation requirement.

## 3. Two separate projects with embedded customer support

Use two separately runnable projects in one repository, each with a frontend, FastAPI backend, configuration, dependencies, and owned database schema. They communicate through APIs. One local PostgreSQL instance hosts separate commerce/support schemas with no application-level cross-project table access. Dedicated role provisioning was declined and is not claimed.

### Project A: e-commerce, AI assistant, and all customer interactions

- Simple demo customer entry using a seeded customer selector; no password screen.
- Small product catalog and checkout flow with dummy payments, sufficient to establish an order.
- Saved sample delivery addresses and display-only dummy payment methods, selectable at checkout. Each order preserves purchase-time snapshots; no real payment processing is involved.
- Seeded product star ratings/review text and seller rating/rater-count summaries. Structured category, brand, color, fit, size, and material support later product filtering.
- Order list and order details with shipment status, delivery promises, and refund records.
- Embedded AI chat, including order selection when the customer has multiple orders. The AI workflow, tools, policy retrieval, and model integration live in the e-commerce backend.
- Ticket list and ticket details showing status and updates.
- Buttons for **Wait for an update** and **Connect to an agent** when appropriate.
- Human replies in the same embedded conversation and in-app notifications for meaningful ticket updates or agent responses, including updates posted while the customer is offline.
- Read-only pending/follow-up states while waiting for human support. The customer is never redirected to the support application.

The storefront should remain small. A customer can also use seeded orders immediately for the portfolio demonstration.

### Project B: public human support workspace

- Public default support page, with no support user ID/password, registration, or operator account-management flow.
- One seeded default support identity. All visitors to this demo page use that same identity and can see all sample tickets.
- Ticket queue and queued human requests; tickets are picked manually. No automatic assignment or multi-agent routing.
- Order context, issue details, previous messages, completed checks, and AI handoff summary.
- Ability to pick a ticket for review, investigate asynchronously, and post public updates without a live session.
- Ability to manually start one live human conversation at a time, with messages delivered into the customer's existing e-commerce chat.
- Ability to end live chat for further investigation, release the live slot, update ticket status, and resolve a case.
- Backend ownership of tickets, shared conversation history, handoffs, and in-app notifications. The e-commerce backend consumes these through the support API.

A ticket is a persistent case record. A human handoff changes who handles the conversation. One case can have both a ticket and a human agent.

Confirmed conversation scope: one order and one issue per conversation, with order selection clarified when initially unknown. Agents can resolve tickets. A later follow-up about the same unresolved case reopens the existing ticket rather than automatically creating another.

## 4. Agreed support rules

| Customer situation | Assistant behavior |
| --- | --- |
| Shipment is still within its promised delivery window | Explain the verified status and expected delivery date. A status question alone does not require a ticket. |
| Delivery or refund promise has been missed | Automatically create a ticket if no matching open ticket exists; explain the ticket and available next steps. |
| Matching open ticket already exists | Reuse it and add relevant information rather than creating a duplicate. |
| Existing ticket's response deadline has passed | Acknowledge the missed deadline, explain the actual status, and ask whether the customer wants to wait or connect to an agent. The missed deadline alone does not automatically trigger human handoff. |
| Customer asks for a human in a delayed delivery/refund case | Explain that a ticket exists or has just been created, then offer **Wait for an update** or **Connect to an agent**. |
| Customer selects human support or rejects further waiting | Honor the choice immediately; do not repeat the waiting prompt. An explicit use of the word "human" is unnecessary. |
| Order says delivered but customer did not receive it | Perform a few relevant checks, then hand off to a human. |
| An item is missing from the box | Identify the item and check for a split shipment, then hand off if the missing-item issue remains. |
| Issue is miscellaneous or unclear | Ask a brief clarifying question; do not assume all miscellaneous issues require the same route. |

### Brief checks before disputed-delivery handoff

For a delivered-but-not-received report, check the selected order, delivery timestamp, delivery messages, and any available delivery evidence. For missing items, identify the ordered and received items and check whether another parcel is expected.

Do not ask customers to repeat checks they already completed. Keep troubleshooting short. A photo can be useful evidence later, but the assistant must not claim to have inspected a photo it cannot access.

### Sentiment and severity

Use sentiment to adapt tone and help recognize refusal to keep waiting. Do not make anger the only escalation criterion: verified facts, the issue type, previous attempts, and the customer's expressed choice matter.

Example: after being offered more waiting, "I have already waited enough; please resolve this now" counts as insisting and triggers human handoff.

Exact handling of exceptional cases such as safety concerns, suspected fraud, and tool failures still needs a short policy discussion. Proposed default for an issue outside the assistant's capabilities: explain the limitation and arrange human support, while accurately reporting whether the handoff succeeded.

## 5. Handoff and unavailable agents

When human support is requested, create/reuse the case and enqueue the request with its context. AI replies stop immediately. Show a pending status in the existing e-commerce chat and disable customer text submission. A manual Start live action from the public support page enables human/customer messages in that same chat. Only one live human conversation can be active across the demo; multiple support browser tabs share that capacity.

While waiting and after the live-wait timeout:

1. Show that the request is pending, preserve history, and keep the chat composer disabled. Enforce the input lock in the backend as well.
2. Use a server-stored timeout, approximately two or three minutes. Proposed configurable default: 180 seconds.
3. If no operator has started live chat when the timeout expires, explain that live support is unavailable and retain the same ticket/request for asynchronous follow-up. The timeout does not close the case or create another ticket.
4. Keep waiting/follow-up input disabled while allowing ticket tracking, history, and notifications on the e-commerce website. Refreshing or reopening the widget restores the same timer/state.
5. A support operator can manually pick the ticket, investigate, post updates, or resolve it while the customer is offline. Starting live chat is a separate action and sends an in-app notification.
6. Notify the customer inside the e-commerce application when review begins, a live conversation starts, an operator replies, or a meaningful ticket update occurs.

Example message:

> A live support agent is not available right now. Your ticket remains queued for follow-up. You can track it here, and we will notify you on this website when support picks it up or posts an update.

Following the agreed software-only scope, "call/notify" means an in-app update rather than an actual phone call, SMS, or email. Do not promise an agent response time unless the system provides one. Ending live chat for investigation releases the live slot and returns the conversation to read-only follow-up; resolving the ticket closes that support interaction.

## 6. The assistant's four tools

| Tool | Responsibility | Important boundary |
| --- | --- | --- |
| View order details | Read the selected customer's order, shipment history, promised dates, seller information, and refund status. | Read-only; do not modify commerce records. |
| Fetch documents | Retrieve relevant delivery, refund, return, and seller-policy passages with source references. | Use retrieved evidence; disclose missing information. |
| Create support ticket | Create or reuse a matching case and record relevant new information. | Automatic for a missed delivery/refund promise; avoid duplicate tickets. |
| Connect to human | Request handoff, attach context, and place it in the manual support queue. | Disable customer input while pending; never automatically assign an agent or announce an unconfirmed connection. |

Ticket lookup, duplicate detection, case updates, agent assignment, and notification delivery are backend responsibilities behind these capabilities; they do not require extra model-facing tools for the initial design.

Successful support actions must return real identifiers and statuses before the assistant announces completion. The AI must never invent a ticket number or claim an agent has joined before assignment.

## 7. Implemented technical stack

| Layer | Choice | Purpose |
| --- | --- | --- |
| Both frontends | HTML, CSS, and vanilla JavaScript | Simple storefront, chat, ticket views, and agent dashboard. |
| Backends | Python with FastAPI in each project | E-commerce serves commerce/AI/customer screens; support serves tickets, conversations, handoffs, operator actions, and notifications. Cross-project interaction uses APIs. |
| AI workflow | Bounded four-step LangGraph workflow | Analyze, gather evidence, apply support rules, and answer. Validated JSON plans use deterministic application dispatch rather than provider-native tool calling. |
| Language model | Configurable Google-hosted Gemma 4 31B instruction-tuned | Default `gemma-4-31b-it`; a live planner call is verified. Account quotas remain provider-controlled and can interrupt real generated answers. |
| Model integration | LangChain `ChatGoogleGenerativeAI` | Structured JSON plans/answers validated by Pydantic; deterministic tool execution follows ownership, scope, and deadline checks. |
| Operational storage | PostgreSQL with separate commerce/support schemas | Each project owns migrations. Support validates external commerce IDs through API, without cross-project foreign keys/direct table access. No new roles were provisioned. |
| Conversation persistence | Support-owned public messages plus an e-commerce PostgreSQL-backed LangGraph checkpointer | Support is authoritative for shared messages/ownership; checkpoints retain AI workflow progress. |
| Policy retrieval | Native PostgreSQL indexed English full-text search | Versioned sources and authored-section chunks in commerce, citable results, no embeddings or vector extension in Phase 1. |
| UI updates | Simple polling initially | Show agent messages, ticket updates, and notifications; streaming can be added if useful. |
| Validation and evaluation | Python scenario tests and structured execution logs | Verify routing, tool results, duplicate prevention, grounded answers, latency, and model usage. |

The two backend manifests and root `uv.lock` record runtime dependencies and exact resolved versions. Vanilla frontends need no Node build. Local scripts apply migrations/seeds explicitly and launch the two servers independently.

### Database and future vector retrieval

Use PostgreSQL for both projects with separately owned schemas. Phase 1 uses its native full-text indexes for the small policy corpus, avoiding a second persistence service and embedding dependency. Neither backend accesses the other's tables. Policies, support messages, and LangGraph checkpoints remain separate. pgvector is an optional future semantic-retrieval experiment, not an installed requirement.

Historical hosting note, checked November 7, 2026 and not reverified for this handover: Supabase Free listed a 500 MB database per project and pausing after one week of inactivity. Future hosting work must recheck its terms and plan data transfer; changing connection settings alone does not move existing records. Current development uses local PostgreSQL.

Historical vector-store shortlist from that planning discussion (not Phase 1 dependencies or freshly verified pricing):

| Option | Cost/setup model | Fit for this project |
| --- | --- | --- |
| PostgreSQL + pgvector | Open-source extension; hosted quotas depend on the provider. | Optional future reuse of the selected database for semantic retrieval. |
| Chroma | Open-source local/self-hosted option; local use is distinct from hosted Chroma Cloud pricing. | Good for a quick local retrieval experiment; adds another persistence component alongside PostgreSQL. |
| Qdrant Cloud | At the November 7 check, the free cluster listed 1 GB RAM/4 GB disk and inactivity limits. | Separate vector-service learning experiment; recheck current terms first. |
| Pinecone | Managed service with a free Starter plan and plan-specific quotas. | Viable alternative; adds another account and service for this small corpus. |

This historical shortlist is not a benchmark or a reason to add another service before measuring the initial lexical retriever.

### Hosted-model and free-tier planning

The default hosted model is Gemma 4 31B (`gemma-4-31b-it`) through the Google API and LangChain. A real planner invocation is verified; the application validates a JSON plan and dispatches tools itself, without relying on native function calling. Free access and quotas depend on the active account/model/project; no unlimited allowance is claimed. A factual turn can require planning and answer-generation requests.

The implemented graph bounds execution, the provider adapter limits retries/timeouts, and quota failures produce a truthful saved response with human-support choices. No document embedding calls occur. Model context uses Still demo data; provider usage terms should be reviewed for any future production deployment.

Orders and ticket statuses come from structured database queries. Document retrieval provides policy explanations; it must not substitute for current transactional data.

Historical technical references checked during the November 7 planning discussion:

- [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview): explicit state and control flow, including human-in-the-loop workflows.
- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence): checkpointed workflow state and conversation continuity.
- [FastAPI features](https://fastapi.tiangolo.com/features/): API validation, API documentation, and underlying web capabilities.
- [LangChain Gemini integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai): `ChatGoogleGenerativeAI` and tool calling.
- [Hosted Gemma through the Gemini API](https://ai.google.dev/gemma/docs/core/gemma_on_gemini_api): Gemma 4 model IDs and function declarations.
- [LangGraph PostgreSQL checkpointer](https://reference.langchain.com/python/langgraph.checkpoint.postgres/PostgresSaver): PostgreSQL-backed workflow persistence.
- [Supabase pgvector](https://supabase.com/docs/guides/database/extensions/pgvector): vector storage inside PostgreSQL.
- [Supabase pricing](https://supabase.com/pricing): current free-plan storage and inactivity limits.
- [Chroma introduction](https://docs.trychroma.com/docs/overview/introduction): retrieval and local/self-hosted availability.
- [Qdrant free cluster](https://qdrant.tech/documentation/cloud/create-cluster/): resources and inactivity lifecycle.
- [Pinecone pricing](https://www.pinecone.io/pricing/): free Starter plan.
- [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing): model-specific free-tier availability and data-use terms.
- [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits): quota dimensions and checking active project limits.

## 8. Workflow and data

Customer message → identify issue and order → read relevant records/documents → apply support rules → answer, create/reuse a ticket, or request human handoff → persist results and update the interfaces.

The model interprets language and drafts explanations. Backend rules validate deadlines, allowed actions, customer/order relationships, duplicate cases, and handoff state. These checks should not depend solely on a prompt.

Conversation state includes customer/order references, issue type, completed checks, existing ticket, handoff choice, conversation owner, and supporting tool results.

Seed a sample dataset with on-time deliveries, overdue shipments, pending refunds, delivered-but-not-received cases, split shipments, existing tickets, and missed ticket deadlines. Include matching policy documents and available/unavailable agent scenarios. Also seed customer addresses, dummy payment profiles, seller rating summaries, and varied product reviews about fit, color, comfort, material, durability, and usage for Phase 2.

Ticket lifecycle: **Open → In review → Resolved**, with reopening for the same unresolved case. Track live handoff separately as **Queued → Assigned → Completed/Cancelled**. Conversation modes are **AI, Waiting for human, Follow-up, Human, Closed**. Waiting/follow-up disable customer text submission. Migrations/models and [API contracts](docs/api-contracts.md) define the implemented schema.

Business deadline evaluation happens when the customer contacts support or views refreshed records. The live-wait timeout is separately evaluated by the support backend on status/claim operations or a small sweep, even when the widget was closed. No automatic assignment or proactive business escalation is required.

## 9. Main challenges and design considerations

| Challenge | Implementation approach |
| --- | --- |
| Hallucinated policies, deadlines, and statuses | Ground answers in tool results and policy passages; say when information is unavailable. Only say "in review" when that is the actual ticket status. |
| Correct escalation across multiple messages | Remember whether the waiting choice was already offered and whether the customer refused; prevent repeated deflection. |
| Duplicate tickets and repeated tool execution | Match customer, order, and issue; make ticket creation safe to retry and return the existing case when appropriate. |
| Distinguishing policy from current order facts | Use document retrieval for policies and database tools for current order/refund/ticket details. |
| AI and human replying simultaneously | Persist conversation ownership, stop AI generation/actions at handoff request, and validate ownership when support accepts any late AI result. |
| Missing records or failed tools | Report failures accurately; do not announce an unconfirmed ticket or handoff. Provide a clear recovery path. |
| Incorrect customer or order context | Keep every query tied to the selected demo customer; ask which order when ambiguous. Production login is outside scope, but record mix-ups must still be prevented. |
| Misleading waiting estimates | Use stored deadlines; never invent an additional waiting period or guarantee an outcome. |
| Instructions embedded in messages or documents | Treat retrieved content as evidence, validate tool arguments, and keep support actions within the four permitted capabilities. |
| Agent availability and UI consistency | Store assignments and notifications durably so both interfaces reflect the same state. |
| Waiting spam, refreshes, and timeout races | Disable customer input in the UI/API; persist the deadline; emit one timeout update and retain the same queued case. |
| Two-project consistency | Use API-validated external references, idempotent requests, and local transactions; no cross-project foreign keys or distributed transaction assumption. |
| Cost and latency | Bound tool loops and document retrieval, and record model usage and response times. |
| Reproducible demonstrations | Use seeded scenarios and capture tool calls, routing decisions, and outcomes. |

## 10. Demonstration and evaluation checklist

Before calling the first version complete, demonstrate these behaviors through the two interfaces:

1. A normal tracking question returns the correct status without opening an unnecessary ticket.
2. A policy answer cites the relevant Still policy document.
3. A first overdue delivery/refund report automatically creates a visible ticket.
4. A repeated report of the same issue reuses the ticket.
5. A missed ticket deadline leads to a truthful update and a wait-or-connect choice.
6. Refusing further waiting or selecting an agent triggers handoff without another waiting prompt.
7. Delivered-but-not-received and unresolved missing-item cases reach human support after brief checks.
8. An unavailable agent produces a queued request that survives leaving and returning to the portal.
9. An agent can claim the request, read its context, and reply; the customer receives an in-app notification.
10. Missing policy evidence or a failed tool does not result in invented information or a false success claim.
11. The entire customer experience remains inside the e-commerce website, including human replies and ticket tracking.
12. Anyone can open the default support demo page and manually pick a sample ticket without signing in.
13. Pending/follow-up customer message writes are rejected, including repeated submissions or direct API requests.
14. The live-wait timeout survives refresh/revisit, produces one status update, and retains the original case.
15. A second live conversation cannot start while the first occupies the default operator's live slot.
16. An operator can investigate and resolve asynchronously; an offline customer sees the saved update/notification on return.

Evaluate routing correctness, ticket duplication, supported factual claims, handoff context completeness, and response latency. Automated and live checks are distinguished in [MODULES.md](MODULES.md); no benchmark accuracy or latency target is invented.

## 11. Handover and later decisions

The implemented first version includes dummy checkout, five Still policy sources, case deduplication/reopening, a configurable 180-second wait, public manual support, and one live slot. Start with the [README](README.md) and [demo guide](docs/demo-guide.md); final verification is recorded in [MODULES.md](MODULES.md).

Future decisions include semantic retrieval/embedding evaluation, product-understanding workflows, hosted database/application deployment, and production identity/payment integrations. Supabase migration must address existing data transfer as well as configuration. Active model quota remains an account-level operational constraint.
