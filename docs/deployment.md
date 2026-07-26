# Kusama deployment

Last verified: 2026-07-27.

Production uses Vercel for web and optionally API, Supabase for
Auth/Postgres/Storage/Realtime, Inngest Cloud for workflows, Modal for compute,
Upstash Redis for live logs, and OpenAI, Resend, Composio, and Stripe.

```text
Browser -> Vercel web -> FastAPI (Vercel or VPS)
              |                    |
              +---- Supabase ------+---- Inngest / Modal / Upstash
                                   +---- OpenAI / Resend / Composio / Stripe
```

Use `app.example.com` for web and `api.example.com` for FastAPI. Never put a
secret in a `NEXT_PUBLIC_` variable. `.env.example` is the local variable list;
`deploy/vps.env.example` is the production API list.

## Local development

### 1. Install

Requirements: Docker, Bun 1.3+, uv 0.11+, Git, and a browser.

```bash
bun install --cwd apps/web --frozen-lockfile
uv sync --locked
```

### 2. Configure Google and Resend

Create a Google OAuth **Web application**:

- Origin: `http://localhost:3000`
- Redirect URI: `http://127.0.0.1:54321/auth/v1/callback`
- Scopes: `openid`, `userinfo.email`, `userinfo.profile`
- Add your Google account as a test user while the app is in Testing.

Export the credentials before every `supabase start` or `db reset`:

```bash
export SUPABASE_AUTH_GOOGLE_CLIENT_ID='...'
export SUPABASE_AUTH_GOOGLE_SECRET='...'
```

Create a Resend API key. `onboarding@resend.dev` can send only to the Resend
account owner; verify a domain to test other recipients. Generate one stable
OTP secret:

```bash
export RESEND_API_KEY='re_...'
export KUSAMA_EMAIL_FROM='Kusama <onboarding@resend.dev>'
export KUSAMA_OTP_SECRET="$(openssl rand -hex 32)"
```

Changing `KUSAMA_OTP_SECRET` invalidates outstanding codes.

### 3. Start services

Infrastructure:

```bash
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
```

Reset disposable data only when needed:

```bash
apps/web/node_modules/.bin/supabase db reset
```

API, terminal 1:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
export SUPABASE_URL="$API_URL"
export SUPABASE_SERVICE_ROLE_KEY="$SERVICE_ROLE_KEY"
export SUPABASE_ANON_KEY="$ANON_KEY"
export WEB_URL=http://localhost:3000
export INNGEST_DEV=1
export KUSAMA_INGESTION_BACKEND=local
export OPENAI_API_KEY='sk-...'
export REDIS_URL=redis://localhost:6379/0
uv run --package kusama-api uvicorn kusama.api:app --reload \
  --host 127.0.0.1 --port 8000
```

The Resend and OTP exports from step 2 must be present in this terminal.
Leave `INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY` unset locally.

Inngest Dev Server, terminal 2:

```bash
bun run --cwd apps/web inngest
```

Repeated `PUT /api/inngest` logs are normal sync traffic.

Web, terminal 3:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
NEXT_PUBLIC_SUPABASE_URL="$API_URL" \
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY" \
NEXT_PUBLIC_APP_URL=http://localhost:3000 \
NEXT_PUBLIC_API_URL=http://localhost:8000 \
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

Complete these steps in order.

### 1. Supabase

Create a hosted project and map its keys:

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

Configure **Authentication -> URL Configuration**:

- Site URL: `https://app.example.com`
- Redirect URL: `https://app.example.com/auth/callback`

Create a production Google OAuth Web client:

- Origin: `https://app.example.com`
- Redirect URI: `https://PROJECT_REF.supabase.co/auth/v1/callback`
- Scopes: `openid`, `userinfo.email`, `userinfo.profile`
- Audience: External; publish the app before opening signup beyond test users.

Enable Google in **Authentication -> Providers** using that client. Disable
Email signup, SMS signup, and anonymous login. Do not expose the Google secret.

After migrations, enable the **Custom Access Token** Postgres hook
`public.email_otp_access_token_hook` under **Authentication -> Hooks**. Before
OTP it issues database role `anon`; after OTP and session refresh it issues
`authenticated`. The verification flag stays in protected `app_metadata`.

Enable backups and run Supabase security/performance advisors before launch.

### 2. Resend

Verify a sending subdomain with SPF and DKIM, then create a sending API key:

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

Create Redis near the API/Modal region and set its TLS URL on FastAPI and in
Modal secret `kusama-redis`:

```bash
redis-cli -u "$REDIS_URL" ping
```

Expected: `PONG`. Use `rediss://`, not Upstash REST credentials.

### 4. Inngest Cloud

Create an Event Key and Signing Key:

- FastAPI receives both as `INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY`.
- Modal secret `kusama-inngest` receives only the Event Key and
  `INNGEST_EVENT_API_BASE=https://inn.gs`.

After FastAPI is public, sync:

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

For Composio, create a project and Google Drive auth config. Put its project
key on FastAPI and in `kusama-composio`; set
`COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID`. Gmail may use managed auth or
`COMPOSIO_GMAIL_AUTH_CONFIG_ID`. Keep the checked-in toolkit versions until
their input schemas are tested. Custom OAuth apps must use Composio's displayed
redirect URI, currently
`https://backend.composio.dev/api/v3.1/toolkits/auth/callback`. The key needs
Tools read, Tool execution write, Sessions write, Connected Accounts
read/write, and Auth Configs read. Users connect from Settings.

### 6. Stripe

Free and Pro have identical features; capacity differs:

| Plan | Price | Owned workspaces | Active projects |
| --- | ---: | ---: | ---: |
| Free | $0 | 1 | 1 |
| Pro | $20/month + compute | 5 | 5 |
| Admin | Internal | Unlimited | Unlimited |

Free allows 5 compute runs and 20 agent turns/day; Pro allows 100 runs and 250
turns/day. Postgres enforces quotas; Modal enforces per-run timeouts.

Create:

1. A `$20/month` recurring Kusama Pro price.
2. Billing Meter `kusama_compute_microusd`, Sum aggregation, customer key
   `stripe_customer_id`, value key `value`.
3. A monthly metered price at `$0.000001` per meter unit.

Set on FastAPI:

```text
STRIPE_SECRET_KEY=...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_ID=price_...
STRIPE_COMPUTE_PRICE_ID=price_...
STRIPE_COMPUTE_METER_EVENT_NAME=kusama_compute_microusd
STRIPE_LIVEMODE=true
```

Create webhook `https://api.example.com/billing/webhooks/stripe` for:

```text
customer.subscription.created
customer.subscription.updated
customer.subscription.deleted
customer.subscription.paused
customer.subscription.resumed
```

Use the webhook endpoint's signing secret, not a Stripe CLI secret. Configure
the Customer Portal to allow cancellation but not arbitrary product switching.
Kusama grants Pro only for the exact configured price pair. Successful paid
runs are charged provider compute plus 5%; Free/admin and unsuccessful runs
are not customer billed. Insert new `compute_resource_prices` rows when rates
change; never rewrite historical prices.

Set `KUSAMA_ADMIN_EMAILS` on FastAPI to the small owner allowlist that should
bypass quotas and customer billing.

### 7. Deploy FastAPI

Choose exactly one target.

#### Vercel

Create a Vercel project with Root Directory `apps/api`, Framework **Other**,
production branch `main`, and no custom build/output command. Add every server
variable in `deploy/vps.env.example` except `API_DOMAIN`, with:

```text
WEB_URL=https://app.example.com
KUSAMA_INGESTION_BACKEND=modal
MODAL_ENVIRONMENT=production
```

Attach `api.example.com`, enable system environment variables, and ensure
Inngest can access `/api/inngest` through any deployment protection.
Regenerate `apps/api/requirements.txt` after Python dependency changes:

```bash
uv export --package kusama-api --no-dev --no-emit-package kusama-api \
  --no-hashes --output-file apps/api/requirements.txt
```

#### Oracle VPS

Reserve a public IP; allow TCP 22 from your IP and 80/443 publicly. Point
`api.example.com` to it, then connect:

```bash
chmod 400 ~/.ssh/oracle-kusama.key
ssh -i ~/.ssh/oracle-kusama.key ubuntu@VPS_PUBLIC_IP
```

Install Docker Engine and Compose from Docker's official Ubuntu repository,
then clone the repository to `/opt/kusama/repo`. Copy and fill the environment:

```bash
cp /opt/kusama/repo/deploy/vps.env.example /opt/kusama/.env
chmod 600 /opt/kusama/.env
cd /opt/kusama/repo
docker compose --env-file /opt/kusama/.env \
  -f deploy/compose.production.yaml up -d --build
curl --fail https://api.example.com/health
```

Expected: `{"status":"ok"}`. Caddy manages TLS. Do not run Supabase, Redis, or
Inngest on this VPS.

### 8. Deploy web on Vercel

Create a second Vercel project with Root Directory `apps/web`, Framework
**Next.js**, install `bun install --frozen-lockfile`, and build
`bun run build`. Add only:

```text
NEXT_PUBLIC_SUPABASE_URL=https://PROJECT_REF.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=...
NEXT_PUBLIC_APP_URL=https://app.example.com
NEXT_PUBLIC_API_URL=https://api.example.com
```

Attach `app.example.com`. Redeploy after changing public variables.

### 9. GitHub deployment workflow

The `deploy-production` workflow applies migrations, deploys Modal, deploys
the VPS when selected, verifies health, and syncs Inngest. Vercel deployments
come from Git integration.

Add these GitHub secrets:

```text
SUPABASE_ACCESS_TOKEN
SUPABASE_DB_PASSWORD
SUPABASE_PROJECT_ID
MODAL_TOKEN_ID
MODAL_TOKEN_SECRET
INNGEST_API_KEY
```

Add these GitHub environment variables:

```text
API_BASE_URL=https://api.example.com
API_DEPLOYMENT_TARGET=vercel
```

Use `API_DEPLOYMENT_TARGET=vps` and also add `VPS_SSH_HOST`, `VPS_SSH_USER`,
`VPS_SSH_PRIVATE_KEY`, and `VPS_SSH_KNOWN_HOSTS` for the Oracle target.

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
