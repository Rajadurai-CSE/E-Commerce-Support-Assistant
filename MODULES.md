# Still — Phase 1 implementation modules

The user authorized completing all Phase 1 modules without intermediate review pauses. Historical module-review gates are superseded. The final handover covers the local storefront, AI support, and human support integration.

See [README.md](README.md) for setup, [demo-guide.md](docs/demo-guide.md) for the walkthrough, and [api-contracts.md](docs/api-contracts.md) for service ownership.

## Module map

| Module | Responsibility | Delivered code | Status |
| --- | --- | --- | --- |
| M01 | Workspace and foundations | uv workspace/lockfile, independent FastAPI packages, validated settings, health/service APIs, Swagger | Implemented |
| M02 | Commerce source data | PostgreSQL migrations, profiles, sample addresses and dummy payments, seller ratings, reviews, orders, shipments/refunds, scoped read APIs | Implemented |
| M03 | Storefront and checkout | 30-product catalog, filters/search/sort, details/reviews, customer-scoped bag, persisted dummy checkout, snapshots, retry keys | Implemented |
| M04 | Support persistence | Support schema, messages, ticket deduplication/reopening, events, manual claims, one live slot, timeout, notifications | Implemented |
| M05 | Simple policy RAG | Six authored Markdown sources, versioned ingestion, section chunks, indexed PostgreSQL English full-text search, citations, explicit unknown behavior | Implemented |
| M06 | Four-tool AI workflow | LangChain Google adapter, JSON plans/answers, bounded LangGraph workflow, deterministic dispatch, checkpoints, guarded support actions, run traces | Implemented |
| M07 | Customer/operator interfaces | Embedded AI/human chat, Wait/Connect, input locks, ticket history/reopen, notifications, public queue/live/update/resolve controls | Implemented |
| M08 | Evaluation and handover | Scenario tests, retry/concurrency protections, setup/startup scripts, README, demo guide | Complete locally; provider limitations documented |

All Phase 1 implementation modules are complete. [Verification results](docs/verification.md) distinguish deterministic tests, real PostgreSQL/browser checks, and live-provider observations.

## Ownership

- Commerce owns catalog/profile/order/refund data, the AI graph, policies, checkpoints, and run traces in the `commerce` schema.
- Support owns conversations, tickets, the default operator, handoffs, and notifications in the `support` schema.
- Customer browsers call e-commerce; operator browsers call support. Backends communicate through HTTP, without cross-project imports or cross-schema reads.
- The backend owns deadlines, case state, waiting locks, and assignment. Browser polling reads persisted state and never fabricates model or support success.

## Implementation decisions

1. Use uv and PostgreSQL: two independent applications and environment files, one root lockfile, no SQLite/JSON business-state fallback.
2. Keep customer interactions in the storefront. The separate public support workspace has one default operator and manual picking, with no sign-in or automatic assignment.
3. Scope each conversation to one order/issue. Reuse matching cases and reopen the same resolved ticket for a related follow-up.
4. Verify missed delivery/refund promises before ticket creation. Open does not mean in review; a missed support commitment does not invent a new deadline.
5. Offer Wait/Connect and honor insistence. Briefly check delivery disputes/missing items before handoff. Waiting/follow-up is read-only, with asynchronous operator updates.
6. Keep initial RAG lexical: native PostgreSQL full-text retrieval, source versioning/citations, no embedding provider or vector extension. pgvector remains an optional future enhancement.
7. Default to configurable Google-hosted `gemma-4-31b-it` through LangChain. A live planner call is verified. Model output is a validated JSON plan; LangGraph dispatches the four permitted tools through application code rather than provider-native tools.
8. Use retry keys and state versions for purchases, messages, support actions, and late AI publication. This is not a claim of a production distributed transaction system.
9. Keep migrations/seeding explicit. Setup never resets data, provisions roles, or invokes the model. Ordinary API startup never migrates.

## Validation record

Run the commands in [README.md](README.md#verify). Coverage includes HTTP/configuration contracts, commerce integrity and checkout retries, source retrieval/versioning, evidence-only answers, ticket deduplication, timeouts/input locks, stale AI rejection, the single live slot, resolution/reopening, and notification ownership. PostgreSQL test changes roll back; model workflow tests use controlled responses.

Final PostgreSQL-backed suite: **124 passed, 1 skipped**, with warnings treated as errors. The skipped check concerns the optional database role that was not provisioned. Ruff lint, formatting, and the uv lockfile check passed. All nine frontend ES modules passed syntax/static checks.

Browser checks verified catalog/details/reviews, persisted checkout, greeting, a cited live policy answer, an AI-created overdue-refund ticket in both applications, handoff input locks, persisted timeout, manual claiming, asynchronous replies, single-live capacity rejection, resolution, and reopening. The live-slot message/release lifecycle is additionally covered by isolated PostgreSQL tests.

Live Google-hosted planner and grounded-answer calls succeeded, including a complete cited customer API response and automatic refund ticket. Intermittent Google `500 INTERNAL` failures also occurred; bounded retries and failure recovery preserve messages and offer human support. Observed successful complete requests took 63.4 seconds for the policy answer and 40.9 seconds for refund ticket creation. No reliable latency or unlimited quota is claimed.

The setup helper was rerun successfully through all five steps, preserving existing orders/cases and, at that checkpoint, six policy sources with 21 chunks. The current Still corpus has five customer policy sources; support workflow rules have moved out of retrieval (see [policy content](docs/policies.md)). Support PostgreSQL tests create/drop an isolated temporary schema, requiring schema DDL permissions; they do not mutate live support cases.

The launcher was exercised on temporary ports: both APIs became responsive, interruption stopped its own children, and both ports were released. Coordinator-owned preview servers were stopped after verification. Run the documented launcher to start your demo.

## Limits and next phase

Local PostgreSQL and Google API access are needed for their respective integration paths. Provider quotas are account-controlled. This demo omits authentication, real payments/carriers, phone/SMS/email, and multi-operator routing. Only one live conversation can run globally. Seed timestamps are stable across reruns, so future delivery promises naturally become past dates as the demo ages.

Product recommendation and review analysis belong to Phase 2. Existing product attributes/reviews/seller ratings provide source data. Supabase hosting/data transfer, semantic retrieval, authentication, production authorization, background workers, and deployment remain follow-up work.
