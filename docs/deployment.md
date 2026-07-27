# Kusama deployment

Last verified: 2026-07-27.

Production uses two Vercel projects—one for web and one for API—plus Supabase for
Auth/Postgres/Storage/Realtime, Inngest Cloud for workflows, Modal for compute,
Upstash Redis for live logs, and OpenAI, Resend, Composio, and Stripe.

```text
Browser -> Vercel web -> Vercel FastAPI
              |                    |
              +---- Supabase ------+---- Inngest / Modal / Upstash
                                   +---- OpenAI / Resend / Composio / Stripe
```

Use `app.example.com` for web and `api.example.com` for FastAPI. Never put a
secret in a `NEXT_PUBLIC_` variable.

## Production shape

Create two separate Vercel projects from this repository:

| Vercel project | Root Directory | Receives |
| --- | --- | --- |
| `kusama-api` | `apps/api` | Server secrets and API configuration |
| `kusama-web` | `apps/web` | Only the four `NEXT_PUBLIC_*` values |

Every repository push deploys both projects. Modal performs expensive or
long-running compute; FastAPI receives requests and hosts the Inngest handler.
The optional Oracle VPS API deployment is documented at the end.

## Where every value goes

Use this table while filling the dashboards. “API environment” means the
`kusama-api` Vercel project's **Settings -> Environment Variables**.

| Obtain from | Value | API environment | Web Vercel environment | Modal secret | GitHub |
| --- | --- | --- | --- | --- | --- |
| Supabase **Project Settings -> API Keys** | Project URL | `SUPABASE_URL` | `NEXT_PUBLIC_SUPABASE_URL` | `kusama-supabase` | — |
| Supabase **API Keys** | Publishable key | `SUPABASE_ANON_KEY` | `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | — | — |
| Supabase **API Keys** | Secret/service-role key | `SUPABASE_SERVICE_ROLE_KEY` | Never | `kusama-supabase` | Never |
| OpenAI **Project -> API keys** | Secret key | `OPENAI_API_KEY` | Never | — | Never |
| Resend **API Keys** | Sending key | `RESEND_API_KEY` | Never | — | Never |
| Upstash database **Connect** | TLS Redis URL (`rediss://`) | `REDIS_URL` | Never | `kusama-redis` | Never |
| Inngest environment **Manage -> Event Keys** | Event key | `INNGEST_EVENT_KEY` | Never | `kusama-inngest` | Never |
| Inngest environment **Manage -> Signing Key** | Signing key | `INNGEST_SIGNING_KEY` | Never | Never | Never |
| Modal account settings | Token ID and secret | `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` | Never | — | Same names |
| Composio project settings | Project API key | `COMPOSIO_API_KEY` | Never | `kusama-composio` | Never |
| Stripe **Developers -> API keys** | Secret key | `STRIPE_SECRET_KEY` | Never | — | Never |
| Stripe webhook endpoint | Signing secret | `STRIPE_WEBHOOK_SECRET` | Never | — | Never |

GitHub needs separate deployment credentials listed later; application secrets
belong on the runtime, not in GitHub, unless a workflow explicitly consumes
them.

## Local development

### 1. Install

Requirements: Docker, Bun 1.3+, uv 0.11+, Git, and a browser.

```bash
bun install --cwd apps/web --frozen-lockfile
uv sync --locked
```

### 2. Create the local environment file

Create one ignored file at the repository root:

```bash
test -f .env.local || cp .env.example .env.local
```

Open `.env.local` and fill:

```text
SUPABASE_AUTH_GOOGLE_CLIENT_ID=...
SUPABASE_AUTH_GOOGLE_SECRET=...
OPENAI_API_KEY=sk-...
RESEND_API_KEY=re_...
KUSAMA_EMAIL_FROM="Kusama <onboarding@resend.dev>"
KUSAMA_OTP_SECRET=<output of openssl rand -hex 32>
```

Create a Google OAuth **Web application**:

- Origin: `http://localhost:3000`
- Redirect URI: `http://127.0.0.1:54321/auth/v1/callback`
- Scopes: `openid`, `userinfo.email`, `userinfo.profile`
- Add your Google account as a test user while the app is in Testing.

Create a Resend API key. `onboarding@resend.dev` can send only to the Resend
account owner; verify a domain to test other recipients. Keep one stable OTP
secret. Changing it invalidates outstanding codes.

Load this file at the start of every terminal used below:

```bash
set -a
source .env.local
set +a
```

### 3. Start services

Terminal 1 — infrastructure:

```bash
set -a
source .env.local
set +a
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
```

Reset disposable data only when needed:

```bash
apps/web/node_modules/.bin/supabase db reset
```

Terminal 2 — FastAPI:

```bash
set -a
source .env.local
set +a
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
export SUPABASE_URL="$API_URL"
export SUPABASE_SERVICE_ROLE_KEY="$SERVICE_ROLE_KEY"
export SUPABASE_ANON_KEY="$ANON_KEY"
uv run --package kusama-api uvicorn kusama.api:app --reload \
  --host 127.0.0.1 --port 8000
```

Leave `INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY` unset locally.

Terminal 3 — Inngest Dev Server:

```bash
set -a
source .env.local
set +a
bun run --cwd apps/web inngest
```

Repeated `PUT /api/inngest` logs are normal sync traffic.

Terminal 4 — web:

```bash
set -a
source .env.local
set +a
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
export NEXT_PUBLIC_SUPABASE_URL="$API_URL"
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY"
bun run --cwd apps/web dev
```

Open `http://localhost:3000/signup`. Google returns through Supabase, then
Kusama requests the six-digit Resend code. Verified accounts skip OTP on later
sign-ins. Password, magic-link, native email OTP, SMS, and anonymous login stay
disabled.

### 4. Verify

```bash
uv run --package kusama-api pytest apps/api/tests
uv run --package kusama-api ruff check apps/api/src apps/api/tests
apps/web/node_modules/.bin/supabase test db
bun run --cwd apps/web typecheck
bun run --cwd apps/web lint
bun run --cwd apps/web build
```

Google `redirect_uri_mismatch` means its redirect URI does not exactly match
`http://127.0.0.1:54321/auth/v1/callback`.

### Optional: Stripe sandbox

Install and authenticate the
[Stripe CLI](https://docs.stripe.com/stripe-cli), then:

```bash
export STRIPE_SECRET_KEY='sk_test_...'
uv run --package kusama-api python scripts/setup-stripe-sandbox.py
stripe login
stripe listen \
  --events customer.subscription.created,customer.subscription.updated,customer.subscription.deleted,customer.subscription.paused,customer.subscription.resumed \
  --forward-to http://127.0.0.1:8000/billing/webhooks/stripe
```

Add the printed price IDs and Stripe listener secret to the API environment:

```text
STRIPE_SECRET_KEY=sk_test_...
STRIPE_PRICE_ID=price_...
STRIPE_COMPUTE_PRICE_ID=price_...
STRIPE_COMPUTE_METER_EVENT_NAME=kusama_compute_microusd
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_LIVEMODE=false
```

Restart FastAPI after exporting these values; a running process cannot read
new shell variables. Keep the listener and Inngest Dev Server running.
Use card `4242 4242 4242 4242`, then verify Settings updates to Pro and a short
successful compute run reaches Stripe as a meter event.

### Optional: cloud Modal from local UI

Modal cannot reach Docker-only Supabase. Use a disposable hosted Supabase
project, deploy Modal to a `dev` environment, and point both local apps at it.
For immediate callbacks, use an Inngest Cloud development environment and a
public HTTPS FastAPI URL; Inngest Cloud cannot invoke localhost. Otherwise
leave Modal's Inngest key unset and let the one-minute database reconciler
detect completion.

## Production

Complete these steps in order. First create a private worksheet:

```bash
test -f .env || cp deploy/api.env.example .env
chmod 600 .env
```

Fill it as each provider is configured. The root `.env` is ignored by Git.
This is only a worksheet: copy its API values into Vercel rather than uploading
the file.

The examples use `https://app.example.com` and `https://api.example.com`.
Replace both everywhere with your real custom domains or generated Vercel URLs.

### 1. Supabase

Create a hosted project at
[database.new](https://database.new). Open **Project Settings -> API Keys**
(or **Connect**) and map its keys:

| Supabase value | Destination |
| --- | --- |
| Project URL | API `SUPABASE_URL`; web `NEXT_PUBLIC_SUPABASE_URL` |
| Publishable/legacy anon key | API `SUPABASE_ANON_KEY`; web `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` |
| Secret/service-role key | API and Modal only |

Apply migrations without seed data:

```bash
apps/web/node_modules/.bin/supabase login
apps/web/node_modules/.bin/supabase link --project-ref PROJECT_REF
apps/web/node_modules/.bin/supabase db push --linked --dry-run
apps/web/node_modules/.bin/supabase db push --linked
```

In the Supabase dashboard configure **Authentication -> URL Configuration**:

- Site URL: `https://app.example.com`
- Redirect URL: `https://app.example.com/auth/callback`

Create a production Google OAuth Web client:

- Origin: `https://app.example.com`
- Redirect URI: `https://PROJECT_REF.supabase.co/auth/v1/callback`
- Scopes: `openid`, `userinfo.email`, `userinfo.profile`
- Audience: External; publish the app before opening signup beyond test users.

Create the Google client in
[Google Auth Platform](https://console.cloud.google.com/auth/clients), then
enable Google in Supabase **Authentication -> Providers** using that client.
Disable
Email signup, SMS signup, and anonymous login. Do not expose the Google secret.

After migrations, enable the **Custom Access Token** Postgres hook
`public.email_otp_access_token_hook` under **Authentication -> Hooks**. Before
OTP it issues database role `anon`; after OTP and session refresh it issues
`authenticated`. The verification flag stays in protected `app_metadata`.

Enable backups and run Supabase security/performance advisors before launch.

### 2. Resend

Open [Resend Domains](https://resend.com/domains), add a sending subdomain, and
copy the displayed DNS records to your DNS provider. Wait for Verified, then
create a key under **API Keys**:

```text
RESEND_API_KEY=re_...
KUSAMA_EMAIL_FROM=Kusama <noreply@updates.example.com>
KUSAMA_OTP_SECRET=<output of openssl rand -hex 32>
```

Store these on FastAPI only. No Resend webhook is required. The
`deliver-run-notifications` Inngest cron drains the durable Supabase outbox
every two minutes. Sends are idempotent and failed rows are abandoned after
five attempts.

### 3. Upstash

Create a Redis database in the
[Upstash console](https://console.upstash.com/redis) near the API/Modal region.
Open **Connect**, copy the Redis TLS URL (not REST URL/token), and place it in
the API environment and Modal secret `kusama-redis`:

```bash
redis-cli -u "$REDIS_URL" ping
```

Expected: `PONG`. Use `rediss://`, not Upstash REST credentials.

### 4. Inngest Cloud

In the [Inngest dashboard](https://app.inngest.com), select the Production
environment. Under **Manage**, create/copy an Event Key and copy the Signing
Key:

- FastAPI receives both as `INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY`.
- Modal secret `kusama-inngest` receives only the Event Key and
  `INNGEST_EVENT_API_BASE=https://inn.gs`.

After FastAPI is public, open **Apps -> Sync new app** and enter:

```text
https://api.example.com/api/inngest
```

Confirm app `kusama`, remote completion/reconciliation, ingestion, run,
notification, and billing functions appear. Production does not run the
Inngest Dev Server or an Inngest container.

### 5. Modal and Composio

Authenticate and create the environment:

```bash
uv run --package kusama-api modal token new
uv run --package kusama-api modal environment create production
```

Generate one connector key and use the same value on FastAPI and Modal:

```bash
uv run --package kusama-api python -c \
  'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Create untracked files:

```text
.secrets/modal-supabase.env
  SUPABASE_URL=https://PROJECT_REF.supabase.co
  SUPABASE_SERVICE_ROLE_KEY=...
.secrets/modal-redis.env
  REDIS_URL=rediss://...
.secrets/modal-connectors.env
  KUSAMA_CREDENTIAL_KEY=...
.secrets/modal-composio.env
  COMPOSIO_API_KEY=...
.secrets/modal-inngest.env
  INNGEST_EVENT_KEY=...
  INNGEST_EVENT_API_BASE=https://inn.gs
```

Publish and deploy:

```bash
uv run --package kusama-api modal secret create kusama-supabase --env production --from-dotenv .secrets/modal-supabase.env --force
uv run --package kusama-api modal secret create kusama-redis --env production --from-dotenv .secrets/modal-redis.env --force
uv run --package kusama-api modal secret create kusama-connectors --env production --from-dotenv .secrets/modal-connectors.env --force
uv run --package kusama-api modal secret create kusama-composio --env production --from-dotenv .secrets/modal-composio.env --force
uv run --package kusama-api modal secret create kusama-inngest --env production --from-dotenv .secrets/modal-inngest.env --force
cd apps/api
uv run modal deploy -m kusama.modal_ingestion --env production
uv run modal deploy -m kusama.modal_product --env production
cd ../..
```

FastAPI needs `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`,
`MODAL_ENVIRONMENT=production`, and `KUSAMA_INGESTION_BACKEND=modal`.

For Composio, create a project in the
[Composio dashboard](https://platform.composio.dev), then create a Google Drive
auth config under **Auth Configs**. Put its project key on FastAPI and in
`kusama-composio`; set
`COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID`. Gmail may use managed auth or
`COMPOSIO_GMAIL_AUTH_CONFIG_ID`. Keep the checked-in toolkit versions until
their input schemas are tested. Custom OAuth apps must use the redirect URI
displayed by Composio for that auth config rather than a copied old URI. The key needs
Tools read, Tool execution write, Sessions write, Connected Accounts
read/write, and Auth Configs read. Users connect from Settings.

### 6. Stripe Sandbox

This hobby deployment permanently uses Stripe Sandbox. Checkout and webhook
behavior are real, but no card network processes money. The web app does not
need the sandbox publishable key because FastAPI creates hosted Checkout
Sessions and returns their URL.

Free and Pro have identical features; capacity differs:

| Plan | Price | Owned workspaces | Active projects |
| --- | ---: | ---: | ---: |
| Free | $0 | 1 | 1 |
| Pro | $20/month + compute | 5 | 5 |
| Admin | Internal | Unlimited | Unlimited |

Free allows 5 compute runs and 20 agent turns/day; Pro allows 100 runs and 250
turns/day. Postgres enforces quotas; Modal enforces per-run timeouts.

Open your sandbox's **Developers/Workbench -> API keys**, reveal the Secret key
beginning with `sk_test_`, and create the catalog from the repository:

```bash
export STRIPE_SECRET_KEY='sk_test_...'
uv run --package kusama-api python scripts/setup-stripe-sandbox.py
```

The command creates or reuses:

1. A `$20/month` Kusama Pro recurring price.
2. Billing Meter `kusama_compute_microusd`.
3. A monthly metered compute price.

Copy `base_price_id` and `compute_price_id` from its JSON output.

Set on FastAPI:

```text
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_ID=price_...
STRIPE_COMPUTE_PRICE_ID=price_...
STRIPE_COMPUTE_METER_EVENT_NAME=kusama_compute_microusd
STRIPE_LIVEMODE=false
```

Inside the same sandbox, open **Workbench -> Webhooks**, create endpoint
`https://api.example.com/billing/webhooks/stripe` for:

```text
customer.subscription.created
customer.subscription.updated
customer.subscription.deleted
customer.subscription.paused
customer.subscription.resumed
```

Reveal that endpoint's `whsec_...` signing secret; it is different from the API
secret and from a local Stripe CLI listener secret. Configure the sandbox
Customer Portal to allow cancellation but not arbitrary product switching.
Kusama grants Pro only for the exact configured price pair. Successful paid
runs are charged provider compute plus 5%; Free/admin and unsuccessful runs
are not customer billed. In Sandbox, these charges are simulated. Insert new
`compute_resource_prices` rows when rates change; never rewrite historical
prices.

Set `KUSAMA_ADMIN_EMAILS` on FastAPI to the small owner allowlist that should
bypass quotas and customer billing.

### 7. Deploy FastAPI on Vercel

Yes: enter the API environment variables while importing this project, before
the first deployment.

1. Open [Add New Vercel Project](https://vercel.com/new) and import this
   repository.
2. Name it `kusama-api`.
3. Set **Root Directory** to `apps/api`.
4. Leave Framework Preset as **Other** and leave Build/Output commands empty.
5. Expand **Environment Variables** and select **Production** for every value.
6. Copy the API values from your private `.env` worksheet. Do not add
   `API_DOMAIN` or any `NEXT_PUBLIC_*` value.
7. Click **Deploy**.

These are required for the complete API:

| Group | Variables |
| --- | --- |
| Web/CORS | `WEB_URL` |
| Supabase | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ANON_KEY` |
| Inngest Cloud | `INNGEST_EVENT_KEY`, `INNGEST_SIGNING_KEY`, `INNGEST_EVENT_API_BASE` |
| Agent | `OPENAI_API_KEY`, `KUSAMA_AGENT_MODEL` |
| Email/OTP | `RESEND_API_KEY`, `KUSAMA_EMAIL_FROM`, `KUSAMA_OTP_SECRET` |
| Modal | `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `MODAL_ENVIRONMENT`, `KUSAMA_INGESTION_BACKEND`, `KUSAMA_MODAL_APP_NAME`, `KUSAMA_PRODUCT_MODAL_APP_NAME` |
| Live logs/connectors | `REDIS_URL`, `KUSAMA_CREDENTIAL_KEY` |
| Composio | `COMPOSIO_API_KEY`, `COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID`, optional Gmail config ID, and both toolkit versions |
| Stripe | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_LIVEMODE`, both price IDs, and `STRIPE_COMPUTE_METER_EVENT_NAME` |
| Owner | `KUSAMA_ADMIN_EMAILS` |

Copy the resource-bound values from `deploy/api.env.example` too, or rely on
their checked-in defaults. Do not set `INNGEST_DEV` in production.

After deployment:

1. Open **Settings -> Domains** and attach `api.example.com`, or keep the
   generated `https://kusama-api.vercel.app` URL.
2. Open **Settings -> Environment Variables** and confirm
   `WEB_URL=https://app.example.com` (or the exact generated web URL).
3. Enable Vercel system environment variables so health reports
   `VERCEL_GIT_COMMIT_SHA`.
4. Redeploy from **Deployments -> latest deployment -> Redeploy** after any
   environment-variable change.
5. Verify `https://api.example.com/health` returns status `ok`.

Do not enable Deployment Protection for `/api/inngest`; Inngest Cloud must be
able to reach it. The checked-in `apps/api/app.py` exports FastAPI, and
`apps/api/pyproject.toml` selects Python 3.14. Regenerate
`apps/api/requirements.txt` after Python dependency changes:

```bash
uv export --package kusama-api --no-dev --no-emit-package kusama-api \
  --no-hashes --output-file apps/api/requirements.txt
```

### 8. Deploy web on Vercel

Import the same repository again as a separate project:

1. Name it `kusama-web`.
2. Set **Root Directory** to `apps/web`.
3. Keep Framework Preset **Next.js**.
4. Set Install Command to `bun install --frozen-lockfile` and Build Command to
   `bun run build`.
5. Before clicking **Deploy**, add only these four **Production** variables:

```text
NEXT_PUBLIC_SUPABASE_URL=https://PROJECT_REF.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=...
NEXT_PUBLIC_APP_URL=https://app.example.com
NEXT_PUBLIC_API_URL=https://api.example.com
```

6. Click **Deploy**, then attach `app.example.com` under
   **Settings -> Domains**.
7. Put the final web URL in the API project's `WEB_URL`, update Supabase and
   Google redirect configuration to that same URL, and redeploy the API.

Use exact URLs without trailing slashes. Do not copy API secrets into the web
project. Add Preview variables only when a separate preview Supabase/backend
exists; otherwise previews should not mutate production data.

### 9. GitHub deployment workflow

The `deploy-production` workflow applies migrations, deploys Modal, deploys
the VPS when selected, verifies health, and syncs Inngest. Vercel deployments
come from Git integration.

Open the repository on GitHub, then **Settings -> Secrets and variables ->
Actions -> Secrets**. Add:

| Secret | Where to obtain it |
| --- | --- |
| `SUPABASE_ACCESS_TOKEN` | Supabase account **Access Tokens** |
| `SUPABASE_DB_PASSWORD` | Database password chosen when the project was created |
| `SUPABASE_PROJECT_ID` | Project ref from Supabase **Project Settings -> General** |
| `MODAL_TOKEN_ID` | Output/environment from `modal token new` |
| `MODAL_TOKEN_SECRET` | Output/environment from `modal token new` |
| `INNGEST_API_KEY` | Inngest profile menu **API Keys** |

On the **Variables** tab add:

```text
API_BASE_URL=https://api.example.com
API_DEPLOYMENT_TARGET=vercel
```

Use `API_DEPLOYMENT_TARGET=vps` and also add `VPS_SSH_HOST`, `VPS_SSH_USER`,
`VPS_SSH_PRIVATE_KEY`, and `VPS_SSH_KNOWN_HOSTS` for the Oracle target.
`VPS_SSH_HOST` is the public IP, `VPS_SSH_USER` is normally `ubuntu`,
`VPS_SSH_PRIVATE_KEY` is the full private-key file contents, and generate
`VPS_SSH_KNOWN_HOSTS` locally with:

```bash
ssh-keyscan -H VPS_PUBLIC_IP
```

### 10. Smoke test and rollback

1. `/health` returns 200 and Inngest lists all functions.
2. A new Google account completes Resend OTP and receives Free limits.
3. A small CSV reaches Ready without refresh; chat and SQL work.
4. A tiny training run produces logs, model, prediction, and metered runtime.
5. Promotion/rollback statuses update without refresh.
6. Drive import and Gmail delivery work through disposable connections.
7. Stripe test Checkout grants Pro; portal cancellation restores Free.
8. Resend sends analysis and model completion messages.

For Vercel, promote/redeploy its previous production deployment. For VPS,
manually run `deploy production` with the previous full `main` commit SHA in
the `revision` input. Fix database schema with a new compensating migration;
never edit an applied migration. See [operations.md](operations.md) for
incidents and data recovery.

## Optional: deploy FastAPI on an Oracle VPS

Skip this section when FastAPI is on Vercel. To switch later, reserve a public
IP, allow TCP 22 from your IP and 80/443 publicly, and point the API domain at
the VPS. Install Docker Engine and Compose using
[Docker's Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/),
then:

```bash
ssh -i ~/.ssh/oracle-kusama.key ubuntu@VPS_PUBLIC_IP
sudo mkdir -p /opt/kusama
sudo chown "$USER":"$USER" /opt/kusama
git clone https://github.com/OWNER/kusama.git /opt/kusama/repo
cp /opt/kusama/repo/deploy/api.env.example /opt/kusama/.env
chmod 600 /opt/kusama/.env
```

Fill `/opt/kusama/.env`, including `API_DOMAIN`, then start:

```bash
cd /opt/kusama/repo
docker compose --env-file /opt/kusama/.env \
  -f deploy/compose.production.yaml up -d --build
curl --fail https://api.example.com/health
```

Set GitHub `API_DEPLOYMENT_TARGET=vps` and add the four VPS SSH secrets described
above. Do not leave a second FastAPI production deployment active on Vercel.

## References

- [Supabase Google login](https://supabase.com/docs/guides/auth/social-login/auth-google)
- [Supabase redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls)
- [Supabase custom access-token hook](https://supabase.com/docs/guides/auth/auth-hooks/custom-access-token-hook)
- [Resend domains](https://resend.com/docs/dashboard/domains/introduction)
- [Inngest deploy](https://www.inngest.com/docs/deploy)
- [Modal environments](https://modal.com/docs/guide/environments)
- [Upstash Redis](https://upstash.com/docs/redis/overall/getstarted)
- [Stripe meters](https://docs.stripe.com/billing/subscriptions/usage-based/meters/configure)
- [Vercel monorepos](https://vercel.com/docs/monorepos)
- [Docker on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
