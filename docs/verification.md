# Still — Phase 1 verification — November 9, 2026

The original integration results below describe a historical checkpoint. The [Still policy rewrite](policies.md) replaced the former six-source corpus with five customer policies. The subsequent addition of [Receiving Your Delivery](../ecommerce/data/policies/receiving.md) brought the collection to six customer policies.

## Still policy rewrite — 2026-12-05

- Local PostgreSQL contains five current policy sources and 34 current chunks. Source hashes match the files, and all 34 embeddings match their current chunk inputs. The longest passage is 852 characters, below the 2,000-character cap.
- The old support source is retired from current retrieval. Its historical document and chunks remain available for saved citations. Re-ingestion and retirement are idempotent.
- All 33 targeted chunking, PostgreSQL knowledge and hybrid-search checks passed outside the Windows sandbox. The sandbox initially blocked PostgreSQL access and native FAISS DLL initialisation.
- The full Python regression run recorded 224 passes, five optional skips and two failures expecting the old API titles. Both assertions were changed to the Still titles and passed on the targeted rerun (2/2). No application behaviour failure remained from that run.
- All 19 JavaScript provider-schema and decision-consistency checks passed. Python lint, checkout JavaScript syntax and whitespace checks passed.
- The local index was explicitly refreshed using cached retrieval weights. No Gemini request, new model download, payment processing or seller-data integration was performed. Earlier model scores and evaluation inputs were preserved rather than relabelled for the new corpus.

The local implementation is complete. These results distinguish controlled workflow tests from calls to the actual model provider.

## Automated checks

```powershell
uv run --locked --all-packages --env-file ecommerce/backend/.env --env-file support/backend/.env pytest --postgres -W error -q
uv run --locked --all-packages ruff check .
uv run --locked --all-packages ruff format --check .
uv lock --check
```

- **124 passed, 1 skipped** in the final PostgreSQL-backed test run. The optional restricted-role test was skipped because role provisioning was not performed.
- Ruff lint and formatting passed. The 73-package lockfile was consistent.
- Both `ecommerce-db check` and `support-db check` reported no migration drift. LangGraph owns its four checkpoint tables separately from Alembic.
- Nine JavaScript ES modules passed syntax checks; imports, HTML selectors, unique IDs, and text rendering were checked.

Coverage includes order ownership and source integrity, immutable checkout snapshots and retry keys, policy versions/current-source retrieval, unsupported/invalid-citation responses, overdue-only ticket actions, persisted multi-turn checks, stale AI publication, provider-failure recovery, message replay, human-mode model bypass, ticket deduplication, timeout/revisit behavior, live-slot release, resolution/reopening, and notification ownership.

Commerce integration tests roll their writes back. Support integration tests create a uniquely named temporary schema, exercise actual PostgreSQL constraints, then drop only that owned schema. They require schema DDL privileges and do not alter the demo's active support cases. Model logic tests use scripted provider results; they do not establish actual model accuracy or account quota.

## Setup and launcher

The five-step setup helper completed on an existing database without resetting orders, support cases, or policy history. The resulting catalog has 30 products, eight categories, and 52 reviews; six policy sources produce 21 section chunks. Checkout demonstration orders are additional to the original eight seeded scenarios.

The launcher started both APIs on temporary ports, passed both health checks, handled interruption, and released both owned ports. Normal startup makes no schema changes. Local secret files remained ignored by Git. No roles were created and nothing was deployed.

## Browser and real HTTP checks

Verified the storefront catalog, product details/reviews/seller ratings, sample address/payment selection, a successful persisted checkout, and order history. Greetings answered without a model call.

Verified that a human request locks customer input, expiry persists the same follow-up case, manual review is distinct from live assignment, public operator updates reach the original widget, another active live session prevents a second assignment, resolving closes a case, and customer Follow up reopens the same ticket and history. The timeout was shortened only in the temporary test server; the application default remains 180 seconds.

Checked the chat layout at a mobile viewport as well as the desktop storefront. Customer and model text is rendered as text, not injected HTML.

## Live Gemma observations

The saved key successfully accessed `gemma-4-31b-it` through LangChain. Direct planner and grounded-answer checks succeeded. Through the complete customer API:

| Scenario | Observed result | Duration |
| --- | --- | --- |
| Clothing return policy | HTTP 200; fourteen-day eligibility answer with an actual retrieved source citation, visible in the storefront | 63.4 s |
| DEMO-1003 pending refund | HTTP 200; verified overdue promise; created an open ticket with the support backend's actual response deadline and Wait/Connect choices; visible in the operator queue | 40.9 s |

Other requests encountered upstream Google `500 INTERNAL` errors. These were provider failures, not invalid credentials or a confirmed quota error. The adapter bounds SDK attempts at two; failed turns save a safe explanation and human-support choices rather than inventing facts. Account availability, latency, and quota are not guaranteed by this verification.

RAG is PostgreSQL lexical retrieval over authored sources. Valid citation IDs and evidence checks reduce unsupported answers, but do not mathematically guarantee that every generated claim is faithful. Broader model evaluation and semantic retrieval are future improvements.

## Scope

No real payments, refunds, carrier actions, calls, SMS/email, authentication, deployment, or Phase 2 product recommendation/review AI were implemented. The public support console and customer selector are intentional local-demo behavior. Start both applications with the command in [README.md](../README.md#run).
