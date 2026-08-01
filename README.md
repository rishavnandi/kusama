# Kusama

Kusama is an agent-native data and machine-learning studio. It imports immutable
datasets, profiles and analyzes them, executes isolated Python, trains and
compares classification or regression models, registers immutable model
versions, serves online and batch predictions, and preserves a durable run,
artifact, lineage, usage, and provenance trail for every operation.

## Local development

The [deployment runbook](docs/deployment.md) is the single source of truth for
local setup and production. It includes the exact provider dashboard paths,
environment-variable destinations, VPS commands, billing setup, and smoke
tests.

For an existing configured checkout, the short version is:

```bash
set -a
source .env.local
set +a
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
```

Then follow
[Local development step 3](docs/deployment.md#3-start-services) to start
FastAPI, Inngest, and the web app in separate terminals.

## MCP

Kusama ships a deliberately narrow MCP server: dataset inspection, durable SQL,
training, model registration, promotion, and run status. It exposes no shell,
raw database, or storage tools. Give it a short-lived user access token:

```bash
KUSAMA_MCP_ACCESS_TOKEN="user-access-token" \
KUSAMA_API_BASE_URL="http://127.0.0.1:8000" \
uv run --package kusama-api python -m kusama.mcp_server
```

The local MCP process receives only the user's bearer token. It calls the
Kusama API and must never receive `SUPABASE_SERVICE_ROLE_KEY`.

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
