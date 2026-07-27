# Kusama

Kusama is an agent-native data and machine-learning studio. It imports immutable
datasets, profiles and analyzes them, executes isolated Python, trains and
compares classification or regression models, registers immutable model
versions, serves online and batch predictions, and preserves a durable run,
artifact, lineage, usage, and provenance trail for every operation.

## Local development

For a clean-machine setup, cloud integration testing, and the complete
production deployment procedure, see [docs/deployment.md](docs/deployment.md).

Requirements: Bun, uv, Docker, and Chrome.

```bash
bun install --cwd apps/web
uv sync --package kusama-api
```

Create a Google OAuth Web client for local development. Add
`http://localhost:3000` as an authorized JavaScript origin and
`http://127.0.0.1:54321/auth/v1/callback` as an authorized redirect URI, then
export its credentials before starting or resetting Supabase:

```bash
export SUPABASE_AUTH_GOOGLE_CLIENT_ID=replace-with-google-client-id
export SUPABASE_AUTH_GOOGLE_SECRET=replace-with-google-client-secret
```

Then start local infrastructure:

```bash
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
```

Start the API from the repository root:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
SUPABASE_URL="$API_URL" \
SUPABASE_SERVICE_ROLE_KEY="$SERVICE_ROLE_KEY" \
SUPABASE_ANON_KEY="$ANON_KEY" \
INNGEST_DEV=1 \
KUSAMA_INGESTION_BACKEND=local \
OPENAI_API_KEY="$OPENAI_API_KEY" \
REDIS_URL=redis://localhost:6379/0 \
RESEND_API_KEY="$RESEND_API_KEY" \
KUSAMA_OTP_SECRET="$KUSAMA_OTP_SECRET" \
uv run --package kusama-api uvicorn kusama.api:app --reload
```

Start the Inngest Dev Server in another terminal:

```bash
bun run --cwd apps/web inngest
```

Start the web app in another terminal:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
NEXT_PUBLIC_SUPABASE_URL="$API_URL" \
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY" \
NEXT_PUBLIC_APP_URL=http://localhost:3000 \
NEXT_PUBLIC_API_URL=http://localhost:8000 \
bun run --cwd apps/web dev
```

Set `RESEND_API_KEY` and a stable random `KUSAMA_OTP_SECRET` of at least 32
characters before starting the API. `KUSAMA_EMAIL_FROM` is optional locally:
Resend's `onboarding@resend.dev` sender is sufficient for an owner-only smoke
test. Production requires a sender on a Resend-verified domain. Open
[http://localhost:3000/signup](http://localhost:3000/signup), continue with
Google, and enter the six-digit email code. Password and email-link
authentication are intentionally disabled.
Uploads are capped at 50 MiB. Inngest normalizes and profiles them in the
background; the dataset page updates when processing finishes. Set
`KUSAMA_AGENT_MODEL` to override the default `openai:gpt-5.4-nano` model.

Production ingestion, isolated Python, training, Drive/Postgres imports, and
inference use deployed Modal applications. Create a Modal secret
named `kusama-supabase` containing the hosted `SUPABASE_URL` and
`SUPABASE_SERVICE_ROLE_KEY`. For Postgres connectors, create
`kusama-connectors` with `KUSAMA_CREDENTIAL_KEY`; create `kusama-redis` with the
production `REDIS_URL` for live training logs; and create `kusama-composio` with
`COMPOSIO_API_KEY` for approved Drive imports. Create `kusama-inngest` with the
production `INNGEST_EVENT_KEY` and `INNGEST_EVENT_API_BASE=https://inn.gs` so
Modal can wake the durable completion function. Gmail actions execute directly
in the durable Inngest worker using the API host's Composio key. Then deploy
from `apps/api`:

```bash
uv run modal deploy -m kusama.modal_ingestion
uv run modal deploy -m kusama.modal_product
```

`KUSAMA_INGESTION_BACKEND=local` is the development fallback for local
Supabase, which cannot be reached from Modal's cloud workers.

Generate the connector encryption key once and keep it in the API and Modal
secret environments:

```bash
uv run --package kusama-api python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Resend and `KUSAMA_OTP_SECRET` are required for account verification and
analysis/model-build completion emails. Stripe, `SENTRY_DSN`, and
`POSTHOG_API_KEY` remain optional; see `.env.example`.
Set `KUSAMA_ADMIN_EMAILS` to a comma-separated owner allowlist for internal
accounts that should bypass product quotas and customer billing.

For local Stripe Checkout, create the sandbox catalog with
`scripts/setup-stripe-sandbox.py`, run `stripe listen` against
`/billing/webhooks/stripe`, and keep the local Inngest server running for
meter-event delivery. The exact local and production billing procedure is in
[docs/deployment.md](docs/deployment.md#6-stripe).

## MCP

Kusama ships a deliberately narrow MCP server: dataset inspection, durable SQL,
training, model registration, promotion, and run status. It exposes no shell,
raw database, or storage tools. Give it a short-lived user access token:

```bash
KUSAMA_MCP_ACCESS_TOKEN="user-access-token" \
uv run --package kusama-api python -m kusama.mcp_server
```

## Checks

```bash
uv run --package kusama-api python -m pytest apps/api/tests
apps/web/node_modules/.bin/supabase test db
bun run --cwd apps/web typecheck
bun run --cwd apps/web lint
bun run --cwd apps/web test:e2e
```

The live upload-to-chat test additionally requires the API, Supabase, Inngest,
a configured OpenAI key, and a Playwright storage state captured after Google
sign-in:

```bash
KUSAMA_LIVE_E2E=1 \
KUSAMA_E2E_STORAGE_STATE=/absolute/path/to/google-auth.json \
bun run --cwd apps/web test:e2e -- --project=desktop tests/dataset-import.spec.ts
```
