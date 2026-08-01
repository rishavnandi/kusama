# Kusama deployment

Last verified: 2026-07-28.

Kusama production uses two Vercel projects from this monorepo:

| Project      | Root Directory | Purpose                         |
| ------------ | -------------- | ------------------------------- |
| `kusama-api` | `apps/api`     | FastAPI and the Inngest handler |
| `kusama-web` | `apps/web`     | Next.js application             |

Supabase provides Auth/Postgres/Storage/Realtime, Inngest Cloud provides durable
workflows, Modal provides compute, and Upstash provides Redis. OpenAI, Resend,
Composio, and Stripe provide the remaining integrations.

```text
Browser -> Vercel web -> Vercel FastAPI
              |                    |
              +---- Supabase ------+---- Inngest / Modal / Upstash
                                   +---- OpenAI / Resend / Composio / Stripe
```

Never place a secret in a `NEXT_PUBLIC_*` variable.

## Local development

### 1. Install

Install Docker, Bun 1.3+, uv 0.11+, Git, and a browser. From the repository
root:

```bash
bun install --cwd apps/web --frozen-lockfile
uv sync --locked
```

### 2. Create local credentials

Create a Google OAuth **Web application**:

- Authorized JavaScript origin: `http://localhost:3000`
- Authorized redirect URI: `http://127.0.0.1:54321/auth/v1/callback`
- Scopes: `openid`, `userinfo.email`, `userinfo.profile`
- Add your Google account as a test user while the app is in Testing.

Create an OpenAI project key and a Resend API key. Resend's
`onboarding@resend.dev` sender can send only to the Resend account owner.

Create the ignored local environment file:

```bash
test -f .env.local || cp .env.example .env.local
```

Fill these values in `.env.local`:

```text
SUPABASE_AUTH_GOOGLE_CLIENT_ID=...
SUPABASE_AUTH_GOOGLE_SECRET=...
OPENAI_API_KEY=sk-...
RESEND_API_KEY=re_...
KUSAMA_EMAIL_FROM="Kusama <onboarding@resend.dev>"
KUSAMA_OTP_SECRET=<output of openssl rand -hex 32>
```

Keep `KUSAMA_OTP_SECRET` stable; changing it invalidates outstanding codes.

### 3. Start the local stack

Use four terminals from the repository root.

Terminal 1 — Supabase and Redis:

```bash
set -a
source .env.local
set +a
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
```

To reset disposable local data:

```bash
set -a
source .env.local
set +a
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

Terminal 4 — Next.js:

```bash
set -a
source .env.local
set +a
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
export NEXT_PUBLIC_SUPABASE_URL="$API_URL"
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY"
bun run --cwd apps/web dev
```

Open `http://localhost:3000/signup`, continue with Google, and enter the
six-digit Resend code.

### 4. Optional local Stripe test

Install the [Stripe CLI](https://docs.stripe.com/stripe-cli), then:

```bash
export STRIPE_SECRET_KEY='sk_test_...'
uv run --package kusama-api python scripts/setup-stripe-sandbox.py
stripe login
stripe listen \
  --events customer.subscription.created,customer.subscription.updated,customer.subscription.deleted,customer.subscription.paused,customer.subscription.resumed \
  --forward-to http://127.0.0.1:8000/billing/webhooks/stripe
```

Put the printed price IDs and listener signing secret in `.env.local`, restart
FastAPI, and use test card `4242 4242 4242 4242`.

### 5. Validate

```bash
uv run --package kusama-api pytest apps/api/tests
uv run --package kusama-api ruff check apps/api/src apps/api/tests
apps/web/node_modules/.bin/supabase test db
bun run --cwd apps/web typecheck
bun run --cwd apps/web lint
bun run --cwd apps/web build
```

## Production: Vercel web and API

Follow this section once, from top to bottom.

### 1. Decide the permanent URLs

Choose the URLs before configuring any provider:

```text
APP_URL=https://app.kusama.autos
API_URL=https://api.kusama.autos
```

Porkbun remains the registrar, but Cloudflare is authoritative because the
domain uses Cloudflare nameservers. Create and edit DNS records only in
Cloudflare. The existing apex, `www`, and Resend mail records can remain in
place.

The two Vercel projects initially receive generated URLs such as
`https://kusama-web.vercel.app` and `https://kusama-api.vercel.app`. Do not use
those generated URLs in production provider settings.

Create the ignored production worksheet:

```bash
test -f .env || cp deploy/api.env.example .env
chmod 600 .env
```

Replace every remaining placeholder in `.env` as the following steps provide
values. This file is a worksheet; Vercel does not read the root file
automatically.

Set the exact confirmed Google email that should receive the admin override:

```text
KUSAMA_ADMIN_EMAILS=rishavnandi2@gmail.com
```

Multiple admin emails are comma-separated.

### 2. Provision Supabase

Create a project at [database.new](https://database.new). In
**Project Settings -> API Keys** copy:

| Supabase value              | Worksheet destinations                                      |
| --------------------------- | ----------------------------------------------------------- |
| Project URL                 | `SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`                  |
| Publishable/legacy anon key | `SUPABASE_ANON_KEY`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` |
| Secret/service-role key     | `SUPABASE_SERVICE_ROLE_KEY`                                 |

Apply migrations without seed data:

```bash
apps/web/node_modules/.bin/supabase login
apps/web/node_modules/.bin/supabase link --project-ref PROJECT_REF
apps/web/node_modules/.bin/supabase db push --linked --dry-run
apps/web/node_modules/.bin/supabase db push --linked
```

In Supabase **Authentication -> URL Configuration** set:

```text
Site URL: APP_URL
Redirect URL: APP_URL/auth/callback
```

Create a production Google OAuth Web client in
[Google Auth Platform](https://console.cloud.google.com/auth/clients):

```text
Authorized JavaScript origin: APP_URL
Authorized redirect URI: https://PROJECT_REF.supabase.co/auth/v1/callback
```

Publish its External audience, then enable Google in Supabase
**Authentication -> Providers**. Disable Email, SMS, and anonymous signup.
The production workflow re-enforces those three disabled providers on every
deploy, preventing dashboard drift. Password checks are unnecessary while
password authentication is disabled and are not available on every plan.

In Supabase **Authentication -> Hooks**, enable the **Custom Access Token**
Postgres hook `public.email_otp_access_token_hook`. Do this before inviting
users.

### 3. Collect provider credentials

This step only creates resources and fills `.env`; nothing is deployed yet.

#### OpenAI

Create a project API key and set:

```text
OPENAI_API_KEY=sk-...
KUSAMA_AGENT_MODEL=openai:gpt-5.4-nano
```

#### Resend

In [Resend Domains](https://resend.com/domains), verify a sending subdomain,
then create an API key:

```text
RESEND_API_KEY=re_...
KUSAMA_EMAIL_FROM="Kusama <noreply@updates.example.com>"
KUSAMA_OTP_SECRET=<output of openssl rand -hex 32>
```

No Resend webhook is required. Inngest later drains the durable notification
outbox.

#### Upstash

Create Redis in the [Upstash console](https://console.upstash.com/redis), open
**Connect**, and copy the TLS Redis URL:

```text
REDIS_URL=rediss://...
```

Use the Redis URL, not the REST URL/token.

#### Inngest Cloud

In the [Inngest dashboard](https://app.inngest.com), select Production. Under
**Manage**, create/copy:

```text
INNGEST_EVENT_KEY=...
INNGEST_SIGNING_KEY=signkey-prod-...
INNGEST_EVENT_API_BASE=https://inn.gs
```

Do not sync the app yet; FastAPI is not public.

#### Modal

Modal environments are separate namespaces inside the same workspace. Secrets
and deployed functions must be in the same environment that the API uses.
Every workspace already has a `main` environment, so use that for the simplest
hobby deployment:

```bash
uv run --package kusama-api modal token new
```

If you want an isolated environment instead, create it once and use
`production` consistently in every command below:

```bash
uv run --package kusama-api modal environment create production
```

Put the token values in `.env`:

```text
MODAL_TOKEN_ID=...
MODAL_TOKEN_SECRET=...
MODAL_ENVIRONMENT=main
KUSAMA_INGESTION_BACKEND=modal
# Free Supabase projects: 50000000. On Pro, match the Storage global file limit.
KUSAMA_MAX_UPLOAD_BYTES=50000000
KUSAMA_MAX_API_BODY_BYTES=1048576
KUSAMA_API_BODY_TIMEOUT_SECONDS=30
KUSAMA_INFERENCE_WAIT_SECONDS=360
KUSAMA_PUBLIC_API_URL=https://api.kusama.autos
```

Online inference is exposed only through the Kusama API. The Modal prediction
function is not a public web endpoint, so never publish a Modal function URL to
customers.

Do not mix environments: `main` secrets are not visible to a `production`
deployment. If you created `production`, change the value above and replace
every `--env main` below with `--env production`.
The included GitHub production workflow deploys Modal to `main`.

Generate the connector encryption key:

```bash
uv run --package kusama-api python -c \
  'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Set its output as `KUSAMA_CREDENTIAL_KEY`.

#### Composio

Create a project at [Composio](https://platform.composio.dev). Create Google
Drive and Gmail auth configs and use each redirect URI displayed by Composio.
Fill:

```text
COMPOSIO_API_KEY=...
COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID=...
COMPOSIO_GMAIL_AUTH_CONFIG_ID=...
```

Keep the toolkit versions already present in the worksheet. Users connect their
accounts from Kusama Settings.

#### Stripe Sandbox

Open the Stripe Sandbox's **Developers/Workbench -> API keys** and reveal its
`sk_test_...` Secret key. The publishable key is not used by Kusama's hosted
Checkout flow.

Create the sandbox catalog:

```bash
export STRIPE_SECRET_KEY='sk_test_...'
uv run --package kusama-api python scripts/setup-stripe-sandbox.py
```

Copy the JSON output to:

```text
STRIPE_SECRET_KEY=sk_test_...
STRIPE_PRICE_ID=<base_price_id>
STRIPE_COMPUTE_PRICE_ID=<compute_price_id>
STRIPE_COMPUTE_METER_EVENT_NAME=kusama_compute_microusd
STRIPE_LIVEMODE=false
```

Still inside the same sandbox, create a webhook destination for
`API_URL/billing/webhooks/stripe` with:

```text
customer.subscription.created
customer.subscription.updated
customer.subscription.deleted
customer.subscription.paused
customer.subscription.resumed
```

The API does not need to be live when the destination is created; no billing
events exist yet. Reveal its `whsec_...` value and set
`STRIPE_WEBHOOK_SECRET`. Configure the sandbox Customer Portal to allow
cancellation but not arbitrary product switching.

#### Sentry API monitoring

Create a Sentry project with platform **Python/FastAPI**. In its setup wizard,
or under **Project Settings -> Client Keys (DSN)**, copy the DSN:

```text
SENTRY_DSN=https://...@...ingest.sentry.io/...
```

Kusama automatically captures unhandled FastAPI errors and samples 10% of API
performance traces. Default PII collection is disabled. Set this only on the
`kusama-api` Vercel project; the Next.js frontend does not currently include a
Sentry browser SDK.

Optionally verify the DSN before deployment:

```bash
SENTRY_DSN='https://...' uv run --package kusama-api python -c \
  'import os, sentry_sdk; sentry_sdk.init(dsn=os.environ["SENTRY_DSN"]); sentry_sdk.capture_message("Kusama deployment check"); sentry_sdk.flush(timeout=5)'
```

Confirm **Kusama deployment check** appears in the Sentry project.

#### PostHog API analytics

Create a PostHog project. Under **Project Settings** copy the **Project API
Key**—not a personal API key—and the ingestion host:

```text
POSTHOG_API_KEY=phc_...
POSTHOG_HOST=https://us.i.posthog.com
NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN=phc_...
NEXT_PUBLIC_POSTHOG_HOST=https://us.i.posthog.com
```

Use `https://eu.i.posthog.com` for an EU Cloud project. Put the non-public pair
on `kusama-api` and the `NEXT_PUBLIC_` pair on `kusama-web`. The project token is
safe to expose in the browser. Kusama records explicit product events without
dataset rows, prompt contents, credentials, or prediction inputs; browser
autocapture and session recording are disabled.

Optionally verify the project before deployment:

```bash
POSTHOG_API_KEY='phc_...' \
POSTHOG_HOST='https://us.i.posthog.com' \
uv run --package kusama-api python -c \
  'import os; from posthog import Posthog; client = Posthog(os.environ["POSTHOG_API_KEY"], host=os.environ["POSTHOG_HOST"], sync_mode=True); client.capture("Kusama deployment check", distinct_id="deployment-check"); client.shutdown()'
```

Confirm **Kusama deployment check** appears in PostHog Activity.

### 4. Deploy Modal compute

Create these ignored files using values already collected:

```bash
install -m 700 -d .secrets
```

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

Restrict every secret file before publishing it:

```bash
chmod 600 .secrets/*.env
```

Publish the secrets and applications:

```bash
uv run --package kusama-api modal secret create kusama-supabase \
  --env main --from-dotenv .secrets/modal-supabase.env --force
uv run --package kusama-api modal secret create kusama-redis \
  --env main --from-dotenv .secrets/modal-redis.env --force
uv run --package kusama-api modal secret create kusama-connectors \
  --env main --from-dotenv .secrets/modal-connectors.env --force
uv run --package kusama-api modal secret create kusama-composio \
  --env main --from-dotenv .secrets/modal-composio.env --force
uv run --package kusama-api modal secret create kusama-inngest \
  --env main --from-dotenv .secrets/modal-inngest.env --force
cd apps/api
uv run modal deploy -m kusama.modal_ingestion --env main
uv run modal deploy -m kusama.modal_product --env main
cd ../..
```

### 5. Deploy FastAPI on Vercel

Open [Add New Vercel Project](https://vercel.com/new), import this repository,
and configure:

```text
Project name: kusama-api
Root Directory: apps/api
Framework Preset: Other
Build Command: empty
Output Directory: empty
Production branch: main
```

Before clicking **Deploy**, expand **Environment Variables**, select
**Production**, and add every server value from `.env` except:

```text
API_DOMAIN
NEXT_PUBLIC_SUPABASE_URL
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
NEXT_PUBLIC_APP_URL
NEXT_PUBLIC_API_URL
```

The complete server groups are:

| Group                  | Variables                                             |
| ---------------------- | ----------------------------------------------------- |
| Origin                 | `WEB_URL`                                             |
| Supabase               | URL, service-role key, anon/publishable key           |
| Inngest                | Event key, signing key, event API base                |
| Agent                  | OpenAI key and agent model                            |
| Email                  | Resend key, sender, OTP secret                        |
| Modal                  | Token pair, environment, backend, both app names      |
| Connectors             | Redis URL, credential key, Composio values            |
| Billing                | Stripe key, webhook secret, mode, prices, meter event |
| Product                | Resource bounds and `KUSAMA_ADMIN_EMAILS`             |
| Optional observability | `SENTRY_DSN`, `POSTHOG_API_KEY`, `POSTHOG_HOST`       |

Click **Deploy** and enable Vercel system environment variables. Do not protect
`/api/inngest`.

Attach the API hostname:

1. Open **Settings -> Domains** in `kusama-api`.
2. Add `api.kusama.autos`.
3. Copy the exact CNAME target Vercel displays.
4. In Cloudflare **DNS -> Records**, add a `CNAME` named `api` with that target,
   **DNS only** (gray cloud), and TTL **Auto**.
5. If Vercel requests a TXT ownership record, add it exactly as displayed and
   keep it DNS-only.
6. Return to Vercel and wait for **Valid Configuration** and the automatic TLS
   certificate.

Verify:

```bash
dig +short api.kusama.autos CNAME
curl --fail https://api.kusama.autos/health
```

Expected: JSON with `"status":"ok"`.

The checked-in `apps/api/app.py` exports FastAPI and `pyproject.toml` selects
Python 3.14. After dependency changes regenerate:

```bash
uv export --package kusama-api --no-dev --no-emit-package kusama-api \
  --no-hashes --output-file apps/api/requirements.txt
```

### 6. Deploy Next.js on Vercel

Import the same repository again as a separate Vercel project:

```text
Project name: kusama-web
Root Directory: apps/web
Framework Preset: Next.js
Install Command: bun install --frozen-lockfile
Build Command: bun run build
Production branch: main
```

Before clicking **Deploy**, add only these **Production** variables:

```text
NEXT_PUBLIC_SUPABASE_URL=https://PROJECT_REF.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=...
NEXT_PUBLIC_APP_URL=APP_URL
NEXT_PUBLIC_API_URL=API_URL
NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN=phc_...
NEXT_PUBLIC_POSTHOG_HOST=https://us.i.posthog.com
```

Click **Deploy**. Do not put the Supabase service-role key or any API secret in
this project.

Attach the web hostname:

1. Open **Settings -> Domains** in `kusama-web`.
2. Add `app.kusama.autos`.
3. Copy the exact CNAME target Vercel displays.
4. In Cloudflare **DNS -> Records**, add a `CNAME` named `app` with that target,
   **DNS only** (gray cloud), and TTL **Auto**.
5. Add any TXT ownership record requested by Vercel.
6. Wait for **Valid Configuration** and TLS, then open
   `https://app.kusama.autos`.

Do not reuse the apex Vercel A record for these subdomains, and remove any
duplicate `app` or `api` A/AAAA records before adding the CNAMEs. Keep the
Cloudflare proxy disabled: Vercel terminates TLS and serves these SaaS-hosted
applications directly.

After both domains are valid, confirm the production variables exactly match:

```text
kusama-api: WEB_URL=https://app.kusama.autos
kusama-web: NEXT_PUBLIC_APP_URL=https://app.kusama.autos
kusama-web: NEXT_PUBLIC_API_URL=https://api.kusama.autos
```

Redeploy both projects after changing variables. The API permits one exact CORS
origin, so `WEB_URL` must not have a trailing slash.

The URL-dependent provider settings from the earlier steps now resolve to:

| Provider          | Production value                                   |
| ----------------- | -------------------------------------------------- |
| Supabase Site URL | `https://app.kusama.autos`                         |
| Supabase redirect | `https://app.kusama.autos/auth/callback`           |
| Google JS origin  | `https://app.kusama.autos`                         |
| Google redirect   | `https://PROJECT_REF.supabase.co/auth/v1/callback` |
| Stripe webhook    | `https://api.kusama.autos/billing/webhooks/stripe` |
| Inngest sync URL  | `https://api.kusama.autos/api/inngest`             |

The Resend `send.kusama.autos` MX, SPF, and DKIM records are independent of the
web CNAMEs; do not replace or proxy them.

Add Preview variables only when Preview uses separate backend resources;
otherwise Preview should not mutate production data.

### 7. Connect Inngest to the deployed API

In the Inngest Production environment open **Apps -> Sync new app** and enter:

```text
https://api.kusama.autos/api/inngest
```

Confirm app `kusama` and its ingestion, run, reconciliation, notification, and
billing functions appear. Production does not run an Inngest container or the
local Dev Server.

### 8. Configure GitHub deployment automation

Vercel deploys both projects through Git integration. The
`deploy-production` workflow applies Supabase migrations, enforces the hosted
authentication policy, deploys Modal, waits for the matching API commit, and
syncs Inngest.

In GitHub open **Settings -> Secrets and variables -> Actions -> Secrets**:

| Secret                  | Source                           |
| ----------------------- | -------------------------------- |
| `SUPABASE_ACCESS_TOKEN` | Supabase account Access Tokens   |
| `SUPABASE_DB_PASSWORD`  | Hosted project database password |
| `SUPABASE_PROJECT_ID`   | Supabase project ref             |
| `MODAL_TOKEN_ID`        | Modal token                      |
| `MODAL_TOKEN_SECRET`    | Modal token                      |
| `INNGEST_API_KEY`       | Inngest profile -> API Keys      |

On the **Variables** tab add:

```text
API_BASE_URL=https://api.kusama.autos
API_DEPLOYMENT_TARGET=vercel
```

### 9. Confirm the admin account

Sign in with the Google email placed in `KUSAMA_ADMIN_EMAILS` and complete its
Resend OTP. On the first authenticated API request, Kusama grants the reversible
admin override. Cost-bearing operations remain subject to the workspace budget
and high emergency safety caps. Settings should show **Unlimited admin account**.

### 10. Smoke test

1. `https://api.kusama.autos/health` returns 200 with the current Vercel commit.
2. Inngest lists all Kusama functions.
3. A new Google account completes the Resend OTP.
4. A small CSV reaches Ready without refreshing.
5. Dataset chat and SQL return grounded results.
6. A tiny training run streams logs and creates a model.
7. Promotion and rollback update without refreshing.
8. Drive import and Gmail delivery work through disposable connections.
9. Stripe Sandbox Checkout grants Pro and cancellation restores Free.
10. Resend delivers analysis and model-completion notifications.
11. A controlled Sentry check appears in the API project.
12. The optional PostHog deployment check appears in Activity.

### 11. Redeploy and rollback

Environment-variable changes apply only to new deployments. In Vercel use
**Deployments -> latest deployment -> Redeploy** after changing a value.

To roll back application code, open the previous known-good Vercel deployment
and promote it to Production. Fix database schema with a new compensating
migration; never edit an applied migration. See
[operations.md](operations.md) for incidents and data recovery.

## Optional: deploy FastAPI on an Oracle VPS

Skip this section when FastAPI is on Vercel. Install Docker Engine and Compose
using [Docker's Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/),
clone the repository, and copy the same worksheet:

```bash
ssh -i ~/.ssh/oracle-kusama.key ubuntu@VPS_PUBLIC_IP
sudo mkdir -p /opt/kusama
sudo chown "$USER":"$USER" /opt/kusama
git clone https://github.com/OWNER/kusama.git /opt/kusama/repo
cp /opt/kusama/repo/deploy/api.env.example /opt/kusama/.env
chmod 600 /opt/kusama/.env
```

Fill `/opt/kusama/.env`, including `API_DOMAIN`, then:

```bash
cd /opt/kusama/repo
docker compose --env-file /opt/kusama/.env \
  -f deploy/compose.production.yaml up -d --build
curl --fail https://api.example.com/health
```

Set GitHub `API_DEPLOYMENT_TARGET=vps` and add `VPS_SSH_HOST`, `VPS_SSH_USER`,
`VPS_SSH_PRIVATE_KEY`, and `VPS_SSH_KNOWN_HOSTS`. Do not leave a second
production FastAPI deployment active on Vercel.

## Environment destination reference

| Value                        | FastAPI Vercel      | Web Vercel                             | Modal               |
| ---------------------------- | ------------------- | -------------------------------------- | ------------------- |
| Supabase URL                 | `SUPABASE_URL`      | `NEXT_PUBLIC_SUPABASE_URL`             | `kusama-supabase`   |
| Supabase publishable key     | `SUPABASE_ANON_KEY` | `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | —                   |
| Supabase service-role key    | Yes                 | Never                                  | `kusama-supabase`   |
| Inngest Event Key            | Yes                 | Never                                  | `kusama-inngest`    |
| Inngest Signing Key          | Yes                 | Never                                  | Never               |
| Upstash Redis URL            | Yes                 | Never                                  | `kusama-redis`      |
| Modal token                  | Yes                 | Never                                  | —                   |
| OpenAI/Resend/Stripe secrets | Yes                 | Never                                  | Never               |
| Credential encryption key    | Yes                 | Never                                  | `kusama-connectors` |
| Composio API key             | Yes                 | Never                                  | `kusama-composio`   |
| Sentry DSN                   | Optional            | Not configured                         | Never               |
| PostHog project key and host | Optional            | Not configured                         | Never               |

## References

- [Vercel monorepos](https://vercel.com/docs/monorepos)
- [Vercel environment variables](https://vercel.com/docs/environment-variables)
- [Vercel FastAPI](https://vercel.com/docs/frameworks/backend/fastapi)
- [Vercel custom domains](https://vercel.com/docs/domains/set-up-custom-domain)
- [Cloudflare proxy status](https://developers.cloudflare.com/dns/proxy-status/)
- [Supabase Google login](https://supabase.com/docs/guides/auth/social-login/auth-google)
- [Supabase redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls)
- [Supabase custom access-token hook](https://supabase.com/docs/guides/auth/auth-hooks/custom-access-token-hook)
- [Resend domains](https://resend.com/docs/dashboard/domains/introduction)
- [Inngest deploy](https://www.inngest.com/docs/deploy)
- [Modal environments](https://modal.com/docs/guide/environments)
- [Upstash Redis](https://upstash.com/docs/redis/overall/getstarted)
- [Stripe meters](https://docs.stripe.com/billing/subscriptions/usage-based/meters/configure)
- [Sentry FastAPI](https://docs.sentry.io/platforms/python/integrations/fastapi/)
- [PostHog Python](https://posthog.com/docs/libraries/python)
