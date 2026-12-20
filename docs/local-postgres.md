# Still — Local PostgreSQL setup

Selected development approach: PostgreSQL on Windows first; Supabase is a later hosting target. No cloud service is required for the current setup.

## Current state

- PostgreSQL 18.6 installed in `C:\Program Files\PostgreSQL\18`.
- Windows service `postgresql-x64-18` was verified running.
- `127.0.0.1:5432` was verified accepting connections.
- The user confirmed creating `ecommerce_rag` through pgAdmin, with owner `postgres`.
- A read-only command-line query through uv and the ignored e-commerce `.env` file verified authentication to `ecommerce_rag` as `postgres`. The password was passed only through the child process environment and was not printed.
- M02 applied `0001_commerce` and seeded the 12 commerce tables plus Alembic's version table. The support schema remains absent. See [M02 review](module-02.md).
- Restricted runtime-role provisioning was declined and not performed. The current local API uses the existing `postgres` credentials; its HTTP routes are read-only. Original local credentials were preserved.

## Local connection file

Use `ecommerce/backend/.env`, which Git ignores. The tracked `.env.example` documents the non-secret field names. A template can be copied without overwriting an existing file; enter the actual PostgreSQL installation password locally in `ECOMMERCE_DB_PASSWORD`.

```dotenv
ECOMMERCE_ENVIRONMENT=development
ECOMMERCE_DB_HOST=127.0.0.1
ECOMMERCE_DB_PORT=5432
ECOMMERCE_DB_NAME=ecommerce_rag
ECOMMERCE_DB_USER=postgres
ECOMMERCE_DB_PASSWORD="replace-with-local-postgres-password"
```

M02 validates these fields, builds the SQLAlchemy URL from separate components, and exposes actual readiness at `/api/v1/ready`. Use uv's explicit `--env-file ecommerce/backend/.env` when launching the API. Passwords and raw connection URLs are not printed. The support backend remains M01 and requires no database yet.

`postgres` is the initial local setup/migration account. Application access will follow the planned per-project schema/role boundary; the support project will receive its own settings and ownership during its module. The commerce backend must not read support tables simply because they share an instance.

## Optional manual verification

Run in PowerShell; psql prompts locally for the password without placing it in the command:

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" --host=127.0.0.1 --port=5432 --username=postgres --dbname=ecommerce_rag --password --command="SELECT current_database(), current_user();"
```

Expected database/user: `ecommerce_rag` and `postgres`.

## M02 next steps

These steps are completed: uv dependencies, database configuration, commerce-owned migrations/models, sample seeds, and verified read APIs. Stop for M02 review before M03. No support tables were created and the user-created database was not dropped or recreated.

Current RAG uses CPU FAISS with embeddings persisted as ordinary PostgreSQL numeric arrays. The pgvector server extension and a native C++ build toolchain are unnecessary; see [retrieval setup](retrieval.md).

## Later Supabase move

Keep database/schema creation and sample seed data reproducible through migrations and seed commands. Switching environments changes host, port, credentials, and required TLS settings. Reapplying migrations/seeds creates a fresh demo; preserving existing customer/order data requires an explicit data transfer. Do not describe a connection-string change alone as migration of existing data.
