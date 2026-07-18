# Kusama

Kusama is an agent-native data and machine-learning studio. The first working
slice imports CSV or Parquet files, normalizes them to immutable Parquet,
profiles their schema and health with DuckDB, and exposes a read-only SQL view.

## Local development

Requirements: Bun, uv, Docker, and Chrome.

```bash
bun --cwd apps/web install
uv sync --package kusama-api
apps/web/node_modules/.bin/supabase start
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
uv run --package kusama-api uvicorn kusama.api:app --reload
```

Start the Inngest Dev Server in another terminal:

```bash
bun --cwd apps/web run inngest
```

Start the web app in another terminal:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
NEXT_PUBLIC_SUPABASE_URL="$API_URL" \
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY" \
bun --cwd apps/web dev
```

Open [http://localhost:3000/signup](http://localhost:3000/signup), create an
account, and continue to the private dataset workspace. Local Supabase is
configured with email confirmation disabled.
Uploads are capped at 50 MiB. Inngest normalizes and profiles them in the
background; the dataset page updates when processing finishes. Set
`KUSAMA_AGENT_MODEL` to override the default `openai:gpt-5.4-nano` model.

Production ingestion uses the deployed Modal function. Create a Modal secret
named `kusama-supabase` containing the hosted `SUPABASE_URL` and
`SUPABASE_SERVICE_ROLE_KEY`, then deploy from `apps/api`:

```bash
uv run modal deploy -m kusama.modal_ingestion
```

`KUSAMA_INGESTION_BACKEND=local` is the development fallback for local
Supabase, which cannot be reached from Modal's cloud workers.

## Checks

```bash
uv run --package kusama-api python -m pytest apps/api/tests
bun --cwd apps/web run typecheck
bun --cwd apps/web run lint
bun --cwd apps/web run test:e2e
```

The live upload-to-chat test additionally requires the API, Supabase, Inngest,
and a configured OpenAI key:

```bash
KUSAMA_LIVE_E2E=1 bun --cwd apps/web run test:e2e -- --project=desktop tests/dataset-import.spec.ts
```
