# Still — Module 2: PostgreSQL commerce records and read APIs

This module implements the commerce database and source-data reads. The customer storefront is M03; tickets, conversations, and human support storage are M04; model/RAG integration is later. No support tables or vector extension are created by M02.

## What exists

- The 12 commerce tables described in the schema plan, with a frozen Alembic revision `0001_commerce` and `commerce.alembic_version`.
- UUID keys, purchase snapshots, integer minor-unit prices, timezone-aware timestamps, source reviews, seller ratings, and sample checkout profiles.
- Database checks for valid status/rating/currency/amount values, one default profile per customer, and same-customer address/payment selection.
- Composite foreign keys preventing parcel allocations and item refunds from referencing a line from a different order.
- Import-time transactional checks for order totals, overallocated quantities, excessive refunds, false verified reviews, and contradictory tracking summaries.
- Explicit `upgrade`, `seed`, `status`, `check`, and optional `provision` maintenance commands. Startup does not create schemas or seed rows.
- Separate liveness and database/schema readiness endpoints.
- Typed, bounded read APIs; customer-specific order/profile paths always include that customer's ID. This is demo scoping, not production authentication.

The `shipment_items.order_id` guard field is an intentional addition to the planning schema: it makes same-order allocation enforceable with composite foreign keys.

## Local configuration

Continue using the existing ignored `ecommerce/backend/.env`. The administrator DB_* fields are used for migrations/seeding. Passwords stay local and are never written into Alembic configuration, CLI arguments, API responses, or connection error output.

The current local API uses the existing `postgres` setup credentials. Dedicated read-only `commerce_app` provisioning was declined, so no role or credential change was performed. The optional role command remains available for a later explicit decision; its permission verification is skipped when APP_DB_* settings are absent. Do not confuse the read-only HTTP surface with restricted database-role permissions.

M02 also supports `ECOMMERCE_DB_SSLMODE` (default `prefer`) and `ECOMMERCE_DB_CONNECT_TIMEOUT` (default 5 seconds). Supabase can require stricter TLS settings later. URLs are built from separate components, so special characters in the password do not require hand URL-encoding.

## Setup and maintenance

Run from the repository root:

```powershell
uv sync --locked --all-packages
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api ecommerce-db upgrade
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api ecommerce-db seed
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api ecommerce-db status
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api ecommerce-db check
```

`upgrade` only upgrades this project's commerce schema. The first environment bootstrap creates that empty schema before Alembic's version table. `check` compares the owned schema to ORM metadata and does not generate or apply a new revision. The migration environment excludes other schemas during autogeneration.

`seed` inserts missing deterministic primary keys, never drops tables or overwrites rows. Re-running preserves the original relative-time anchor and user edits; conflicting natural keys or inconsistent data cause a transaction rollback instead of silent repair. The first seed uses the current UTC time, so an initially on-time shipment can become genuinely overdue on a later day. There is no background shipment simulator.

Optional role setup, **not run for this module**:

```powershell
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api ecommerce-db provision
```

This creates a restricted read-only commerce login and adds generated APP_DB_* credentials to the existing ignored `.env`, preserving DB_* administrator credentials. The app chooses APP_DB_* when configured; migrations/seeding keep using DB_*. Restart after changing environment variables. Provisioning is local maintenance, not an application user/login feature.

## Review the running API

Stop any old e-commerce server in its terminal, then run:

```powershell
uv run --locked --env-file ecommerce/backend/.env --package ecommerce-api uvicorn ecommerce_api.main:app --host 127.0.0.1 --port 8000
```

Open [Swagger docs](http://127.0.0.1:8000/docs). The explicit `--env-file` matters: M01's credential-free command still serves liveness/docs, but database reads return 503 until configuration is loaded.

| Endpoint | Review purpose |
| --- | --- |
| `GET /api/v1/health` | Process liveness; does not claim database readiness |
| `GET /api/v1/ready` | PostgreSQL connectivity and expected migration/schema state |
| `GET /api/v1/customers` | Choose DEMO-001 or DEMO-002 and copy its UUID |
| `GET /api/v1/customers/{id}` | Read a sample identity |
| `GET /api/v1/customers/{id}/addresses` | Saved sample addresses |
| `GET /api/v1/customers/{id}/payment-methods` | Display-only payment profiles |
| `GET /api/v1/sellers` | Seller score/rater count, including an unrated seller |
| `GET /api/v1/products` | Catalog, category/color/fit filters, derived review totals/averages |
| `GET /api/v1/products/{id}` | One active sellable variant |
| `GET /api/v1/products/{id}/reviews` | Original review text, stable review IDs, dates, verified-purchase provenance |
| `GET /api/v1/customers/{id}/orders` | Paginated orders for that customer |
| `GET /api/v1/customers/{id}/orders/{order_id}` | Purchase snapshots, items, allocated parcels, ordered tracking events, refunds, and factual overdue flags |

List endpoints support `limit` (1–100) and `offset` (nonnegative). Saved profile lists are small per-customer lists. Product reviews do not disclose their purchase-line/order identifiers. Money is integer minor units; the sample seed currency is INR (149900 means INR 1,499.00). Product opinions and seller-service ratings are separate.

Missing or wrong-customer records return 404; malformed identifiers/query values return 422. An unavailable/unconfigured database returns a safe 503 response without raw connection/SQL details. `ready` can be 503 while process `health` remains 200.

Order-level delivery_overdue evaluates the order's promise. Each parcel separately evaluates its own promise, falling back to the order deadline. Refund overdue is separate and applies only to pending/processing refunds. Responses use UTC timestamps; no time estimate is invented when a source deadline is absent.

## Seed scenarios

| Order | Customer | Initial scenario |
| --- | --- | --- |
| DEMO-1001 | DEMO-001 / Aarav | Shipment in transit and initially within its delivery promise |
| DEMO-1002 | DEMO-001 / Aarav | Delivery four days overdue; last scan six days old |
| DEMO-1003 | DEMO-001 / Aarav | Delivered order with a pending refund three days overdue |
| DEMO-1004 | DEMO-001 / Aarav | Carrier says delivered; usable for a customer disputing receipt |
| DEMO-1005 | DEMO-001 / Aarav | T-shirt delivered in parcel A; jeans still in parcel B |
| DEMO-1006 | DEMO-001 / Aarav | Completed refund; no longer treated as pending/overdue |
| DEMO-1007 | DEMO-001 / Aarav | Two items recorded in one delivered parcel; usable for a missing-item report |
| DEMO-1008 | DEMO-002 / Maya | Another customer's delivered order, for ownership tests |

The source database records carrier/refund facts. A delivered-not-received or missing-item allegation is a later support conversation, not an invented assertion that changes the carrier's source state. No support cases are seeded in M02.

Totals: 2 customers, 3 addresses, 3 payment profiles, 3 sellers, 6 products, 8 orders, 10 purchased lines, 9 parcels, 10 parcel allocations, 18 tracking events, 2 refunds, 4 reviews.

## Code map

- `ecommerce_api/config.py`: validated connection components and secret handling.
- `ecommerce_api/database.py`: lazy engine, request sessions, schema readiness.
- `ecommerce_api/commerce/models.py`: commerce-only ORM tables and row constraints.
- `ecommerce_api/commerce/schemas.py`: public Pydantic read contracts.
- `ecommerce_api/commerce/repository.py`: batched order records and catalog/review queries.
- `ecommerce_api/commerce/service.py`: owner checks, read assembly, deadline calculations.
- `ecommerce_api/commerce/routes.py`: bounded HTTP reads and demo profile lists.
- `ecommerce_api/commerce/seed.py` / `integrity.py`: repeatable sample imports and cross-row validation.
- `ecommerce_api/cli.py`: explicit maintenance commands.
- `ecommerce/backend/migrations/`: frozen schema revision, not ORM create_all at startup.

## Verification

```powershell
uv run --locked --all-packages pytest -W error
uv run --locked --all-packages --env-file ecommerce/backend/.env pytest --postgres -W error
uv run --locked --all-packages ruff check .
uv run --locked --all-packages ruff format --check .
```

Without `--postgres`, integration checks are explicitly skipped. With it, the database must already be migrated and seeded. Tests modify data only inside rollback-isolated transactions and do not recreate/drop this database or its schema. Scenario clocks are anchored to the original seed so tests do not fail merely because the demo has aged. The real HTTP check uses an ephemeral port and terminates its own child server; it does not occupy ports 8000 or 8001 after completion.

Runtime-role permissions are not claimed as verified when optional provisioning is absent. Review M02 output/code before beginning M03.

Recorded result: **38 passed, 1 skipped**, with warnings treated as errors. The skipped check is dedicated runtime-role permissions. Actual PostgreSQL data/constraints, schema isolation, readiness, customer scoping, and the temporary live HTTP server were exercised successfully. Alembic reports no model/schema drift.
