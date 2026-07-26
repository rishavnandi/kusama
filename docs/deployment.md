# Kusama development and production deployment

Last verified: 2026-07-27.

This is the canonical runbook for the current repository. The simplest
production topology uses two Vercel projects (web and API), Supabase for
Auth/Postgres/Storage/Realtime, Inngest Cloud for durable workflows, Modal for
compute, and Upstash Redis for live run logs. The checked-in Docker/Caddy files
remain a supported API alternative for the ARM64 Oracle Cloud VM.

```text
Browser -> Vercel web -> Vercel FastAPI
              |               |
              +-- Supabase ---+-- Inngest Cloud
                              +-- Modal
                              +-- Upstash Redis
                              +-- OpenAI / Composio / Stripe
```

If you choose the VPS alternative, do not run Supabase, Redis, or Inngest on
it; run only Caddy and the API. Modal handles ingestion, isolated Python,
training, Drive/Postgres imports, and prediction compute. Bounded Gmail actions
run in the durable Inngest worker.

## Why the FastAPI project is now serverless-safe

Kusama implements an event-triggered detached protocol instead of holding a
FastAPI or Inngest request open for Modal:

1. An Inngest step spawns Modal and atomically records the Modal call ID.
2. The step returns immediately, leaving the run in `running` state.
3. Modal stores its bounded result (or generic failure) in the service-only
   `remote_executions` table, then sends `kusama/remote.completed` containing
   only the deterministic completion token.
4. A separate idempotent Inngest function consumes the row transactionally,
   meters runtime, and finalizes the run or dataset.
5. A one-minute reconciliation function republishes lost callbacks and cancels
   overdue Modal calls. Cancellation events also terminate persisted calls.

The database result and provider call ID are the source of truth; the event is
only a wake-up signal. This applies to ingestion, transforms, Python analysis,
training, batch prediction, and connector imports. The original Inngest
function checkpoints immediately, so Vercel duration no longer tracks the
selected Modal runtime. SQL previews, chat, auth, billing, and Gmail remain
bounded HTTP operations.

References: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python),
[Vercel function limits](https://vercel.com/docs/functions/limitations),
[Vercel 30-minute functions](https://vercel.com/changelog/vercel-functions-can-now-run-up-to-30-minutes),
and [Inngest on Vercel](https://www.inngest.com/docs/deploy/vercel).

## 1. Secrets and domains

Use two DNS names whether the API is on Vercel or the VPS:

- `app.example.com`: Vercel frontend.
- `api.example.com`: the FastAPI Vercel project, or the Oracle VPS public IP.

Never commit a real `.env`, Supabase secret/service-role key, OpenAI key,
Inngest key, Modal token, Redis URL, connector key, or SSH private key. Values
whose names start with `NEXT_PUBLIC_` are intentionally sent to browsers; no
secret belongs in one.

The API currently permits one exact browser origin. Set `WEB_URL` to the final
Vercel production URL, without a trailing slash. Use separate staging projects
for previews rather than pointing arbitrary preview deployments at production.

## 2. Local development

### Prerequisites

- Docker Engine/Desktop with Compose.
- Bun 1.3 or newer.
- uv 0.11 or newer.
- Git and a browser.
- PostgreSQL client tools (`psql`) for direct local entitlement inspection.
- An OpenAI API key for dataset chat.
- A Google Cloud OAuth Web client for user authentication.
- Stripe CLI only when testing Checkout and signed webhooks locally.

Install dependencies from the repository root:

```bash
bun install --cwd apps/web --frozen-lockfile
uv sync --locked
```

In Google Auth Platform, configure the consent screen before creating an OAuth
2.0 **Web application** client:

1. Set the app name and support email under **Branding**.
2. Under **Audience**, use External and add the Google accounts that will test
   the app while its publishing status is Testing.
3. Under **Data Access**, retain only `openid`, `userinfo.email`, and
   `userinfo.profile`. Kusama authentication needs no Drive or Gmail scopes;
   those connections are handled separately by Composio.
4. Create a Web application client. Add `http://localhost:3000` as an
   authorized JavaScript origin and this exact authorized redirect URI:

```text
http://127.0.0.1:54321/auth/v1/callback
```

The redirect URI belongs to Supabase Auth, not Kusama's `/auth/callback`
route. Export the client credentials in every shell that starts or resets
Supabase. Do not commit them:

```bash
export SUPABASE_AUTH_GOOGLE_CLIENT_ID='replace-with-client-id'
export SUPABASE_AUTH_GOOGLE_SECRET='replace-with-client-secret'
```

### Start local infrastructure

Supabase runs its local services in Docker. Redis is the only service in the
repository Compose file:

```bash
apps/web/node_modules/.bin/supabase start
docker compose up -d redis
apps/web/node_modules/.bin/supabase status
```

If migrations changed or local state is disposable, rebuild the local database:

```bash
apps/web/node_modules/.bin/supabase db reset
apps/web/node_modules/.bin/supabase test db
```

`db reset` destroys local database data. It does not affect a hosted project.

### Start the API

In terminal 1, from the repository root:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
export SUPABASE_URL="$API_URL"
export SUPABASE_SERVICE_ROLE_KEY="$SERVICE_ROLE_KEY"
export SUPABASE_ANON_KEY="$ANON_KEY"
export WEB_URL=http://localhost:3000
export INNGEST_DEV=1
export KUSAMA_INGESTION_BACKEND=local
export OPENAI_API_KEY='replace-with-a-local-development-key'
export REDIS_URL=redis://localhost:6379/0
export RESEND_API_KEY='replace-with-a-resend-test-key'
export KUSAMA_EMAIL_FROM='Kusama <onboarding@resend.dev>'
export KUSAMA_OTP_SECRET='replace-with-at-least-32-random-characters'
uv run --package kusama-api uvicorn kusama.api:app --reload --host 127.0.0.1 --port 8000
```

Do not set `INNGEST_EVENT_KEY` or `INNGEST_SIGNING_KEY` for local development.
`KUSAMA_INGESTION_BACKEND=local` is required because Modal cannot reach the
Docker-only local Supabase endpoint.

Create a Resend API key and use one of these local configurations:

- For a quick smoke test, keep `Kusama <onboarding@resend.dev>` as the sender
  and sign in with the email address that owns the Resend account. Resend's
  shared test domain cannot send to arbitrary recipients.
- To test other Google accounts, verify a domain or subdomain in Resend, wait
  for SPF and DKIM to report **Verified**, and set `KUSAMA_EMAIL_FROM` to an
  address on that exact domain.

Generate the OTP secret once with `openssl rand -hex 32` and keep it stable for
that environment. Changing it invalidates outstanding verification codes.
Resend is called by FastAPI and the Inngest worker registered by FastAPI; none
of these three values belongs in the frontend environment.

### Start Inngest and the web app

In terminal 2:

```bash
bun run --cwd apps/web inngest
```

This starts the local Inngest Dev Server and syncs
`http://localhost:8000/api/inngest`. Repeated `PUT /api/inngest` entries are
normal discovery/sync traffic from that server.

In terminal 3:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
NEXT_PUBLIC_SUPABASE_URL="$API_URL" \
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$PUBLISHABLE_KEY" \
NEXT_PUBLIC_APP_URL=http://localhost:3000 \
NEXT_PUBLIC_API_URL=http://localhost:8000 \
bun run --cwd apps/web dev
```

Open `http://localhost:3000/signup` and continue with Google. The callback
returns through local Supabase, exchanges the PKCE code at
`/auth/callback`, and establishes the SSR cookie session. New users must then
enter the six-digit code sent through Resend before product routes or APIs are
available. Codes expire after ten minutes, permit five attempts, and can be
requested once per minute. Public password, email-link, and email-signup paths
remain disabled.

If Google returns `redirect_uri_mismatch`, compare the URI shown in the error
with the Google client's authorized redirect URI; it must use
`127.0.0.1:54321`, not `localhost:3000`. If Supabase returns the user to the
wrong application URL, check `[auth].site_url` and
`[auth].additional_redirect_urls` in `supabase/config.toml`, then restart local
Supabase.

To verify the complete account flow:

1. Use a Google account that has no Kusama session and open `/signup`.
2. Confirm Google returns to `/auth/callback`, followed by `/verify-email`.
3. Enter the Resend code and confirm the browser reaches the requested product
   route without another sign-in.
4. Sign out and sign in again; verified accounts should not receive another
   code.
5. In local PostgreSQL, confirm the protected flag exists in app metadata:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
psql "$DB_URL" -c "
select email, raw_app_meta_data ->> 'provider' as provider,
       raw_app_meta_data ->> 'email_otp_verified' as otp_verified
from auth.users order by created_at desc limit 5;"
```

Never move `email_otp_verified` to user metadata. Users can edit user metadata;
authorization decisions must use protected app metadata.

New accounts use the Free entitlement: one owned workspace and one active
project. All analysis, training, registry, deployment, and connector features
remain available. To exercise Pro capacity locally, update only the disposable
local account after it has signed up:

```bash
eval "$(apps/web/node_modules/.bin/supabase status -o env)"
psql "$DB_URL" -c "
insert into public.account_entitlements (user_id, plan, subscription_status)
select id, 'pro', 'active' from auth.users where email = 'YOUR_LOCAL_EMAIL'
on conflict (user_id) do update
set plan = excluded.plan, subscription_status = excluded.subscription_status;"
```

Pro permits five owned workspaces and five active projects in total. Archiving
a project releases one project slot. Shared workspaces remain governed by their
billing owner, so adding another owner or editor does not bypass resource
limits.

### Test Stripe billing locally

Use a Stripe sandbox secret; never use a live key against local Supabase. Create
or reuse the exact two-price catalog:

```bash
export STRIPE_SECRET_KEY=sk_test_...
uv run --package kusama-api python scripts/setup-stripe-sandbox.py
```

Copy the printed `base_price_id` and `compute_price_id` into an untracked
`.env.local`, together with the sandbox key:

```dotenv
STRIPE_SECRET_KEY=sk_test_...
STRIPE_PRICE_ID=price_...
STRIPE_COMPUTE_PRICE_ID=price_...
STRIPE_COMPUTE_METER_EVENT_NAME=kusama_compute_microusd
STRIPE_LIVEMODE=false
```

In a fourth terminal, authenticate the Stripe CLI and forward signed events:

```bash
stripe login
stripe listen \
  --events customer.subscription.created,customer.subscription.updated,customer.subscription.deleted,customer.subscription.paused,customer.subscription.resumed \
  --forward-to http://127.0.0.1:8000/billing/webhooks/stripe
```

Copy the listener's `whsec_...` value into `STRIPE_WEBHOOK_SECRET`, then source
`.env.local` before starting the API. The listener secret is local and changes
when a new listener is created. Keep the local Inngest Dev Server running: its
`report-compute-usage` function drains billable usage every two minutes.

Sign up with a disposable local account, open `/pricing`, complete Checkout
with Stripe's `4242 4242 4242 4242` test card and any future expiry/CVC, then
confirm Settings changes to `PRO · ACTIVE` without a refresh. Run a short
successful compute job and verify the Stripe test customer receives a meter
event. Cancel in the billing portal and confirm the account returns to Free.
Failed/cancelled runs, Free accounts, and admin accounts record provider cost
but do not emit customer meter events.

### Local checks

```bash
uv run --package kusama-api pytest apps/api/tests
uv run --package kusama-api ruff check apps/api/src apps/api/tests
apps/web/node_modules/.bin/supabase test db
bun run --cwd apps/web typecheck
bun run --cwd apps/web lint
bun run --cwd apps/web build
```

For the browser upload/chat test, keep all four services running. First capture
a disposable Google session once:

```bash
bunx playwright codegen \
  --save-storage=/tmp/kusama-google-auth.json \
  http://localhost:3000/login
```

Complete Google sign-in, then close the codegen browser and run:

```bash
KUSAMA_LIVE_E2E=1 \
KUSAMA_E2E_STORAGE_STATE=/tmp/kusama-google-auth.json \
bun run --cwd apps/web test:e2e -- --project=desktop tests/dataset-import.spec.ts
```

### Test local UI with cloud Modal

Use a non-production hosted Supabase project. Point the local API and web app
at that same hosted project, deploy Modal into a `dev` environment, set
`MODAL_ENVIRONMENT=dev`, `KUSAMA_INGESTION_BACKEND=modal`, and provide Modal
credentials to the API. You may keep the local Inngest Dev Server: leave
`INNGEST_EVENT_KEY` out of the `kusama-inngest` Modal secret and the one-minute
reconciler will detect the persisted result in hosted Supabase. For immediate
callbacks, use an Inngest Cloud development environment, put its Event Key in
`kusama-inngest`, expose the local API through a temporary HTTPS tunnel (or
deploy a development FastAPI project), and sync that public
`https://.../api/inngest` URL in Inngest. Inngest Cloud cannot invoke localhost.
Never point a cloud Modal container at a localhost callback URL. This exercises
real Modal compute without exposing local Supabase.

## 3. Supabase production

Create a hosted Supabase project and save its project reference and database
password. In Project Settings -> API, copy:

- Project URL -> `SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_URL`.
- Publishable key, or legacy `anon` key -> browser
  `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` and API `SUPABASE_ANON_KEY`.
- Secret/service-role key -> API and Modal `SUPABASE_SERVICE_ROLE_KEY` only.

Apply migrations from the repository; do not create or edit production tables
manually in the dashboard:

```bash
apps/web/node_modules/.bin/supabase login
apps/web/node_modules/.bin/supabase link --project-ref PROJECT_REF
apps/web/node_modules/.bin/supabase db push --linked --dry-run
apps/web/node_modules/.bin/supabase db push --linked
```

Do not add `--include-seed` in production. Migrations create the private
`datasets` and `artifacts` buckets, RLS policies, service-role-only billing
RPCs, and Realtime publication entries. Confirm `account_entitlements` is in
the `supabase_realtime` publication; the Settings page uses it to reflect
subscription changes without polling or a page refresh.

In Authentication -> URL Configuration:

- Set Site URL to `https://app.example.com`.
- Add `https://app.example.com/auth/callback` to Redirect URLs.
- Use the exact production callback rather than a wildcard.
- Add localhost or Vercel preview wildcards only to a separate non-production
  Supabase project.

In Google Auth Platform, create a production OAuth Web client:

- Authorized JavaScript origin: `https://app.example.com`.
- Authorized redirect URI:
  `https://PROJECT_REF.supabase.co/auth/v1/callback`.
- Consent-screen scopes: `openid`, `userinfo.email`, and `userinfo.profile`.
- Publish the app when it is ready for users outside the test-user list.

Brand verification and an Auth custom domain are optional but recommended
before launch so the consent screen clearly identifies Kusama. In Supabase
**Authentication -> Providers**:

1. Enable Google and enter that client ID and secret.
2. Disable Email signup. Do not enable password, magic-link, or native email
   OTP login elsewhere in the application.
3. Leave anonymous authentication disabled.

Google redirects only to Supabase; Supabase then redirects to the allow-listed
Kusama `/auth/callback` route. Never place the Google client secret in Vercel or
any `NEXT_PUBLIC_` variable.

Before real data, enable database backups, review Storage limits, and run the
Supabase security/performance advisors. Applied migrations are forward-only;
fix production schema mistakes with a new migration.

The account-plan migration adds `workspaces.billing_owner_id`, backfills it
from the earliest owner membership, and installs atomic quota checks in the
service-only creation RPCs. Do not recreate workspace or project insertion in
frontend code or a second API route; those RPCs are the enforcement boundary.

References: [database migrations](https://supabase.com/docs/guides/deployment/database-migrations),
[redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls), and
[production checklist](https://supabase.com/docs/guides/deployment/going-into-prod).

### Resend transactional email

Use a dedicated sending subdomain such as `updates.example.com` so
transactional mail has isolated reputation. Add Resend's SPF and DKIM records,
wait until the domain reports **Verified**, optionally add DMARC, and create an
API key restricted to sending. The address in `KUSAMA_EMAIL_FROM` must use that
verified domain. Store these values only on the API host:

```text
RESEND_API_KEY=re_...
KUSAMA_EMAIL_FROM=Kusama <noreply@example.com>
KUSAMA_OTP_SECRET=<output of openssl rand -hex 32>
```

The OTP secret must remain stable and must not be copied to Vercel's frontend
project. Kusama stores only HMAC hashes of short-lived codes in Supabase.
Google OAuth remains the first authentication factor; native Supabase email
OTP login stays disabled because enabling it would create an email-only route
around Google authentication.

After applying migrations, open Supabase Authentication -> Hooks and enable
the **Custom Access Token** Postgres hook and select
`public.email_otp_access_token_hook`. The migration grants execution only to
`supabase_auth_admin`; do not add `anon` or `authenticated` grants. Local
Supabase enables the same hook in `config.toml`. It assigns the `anon` database
role to sessions until protected `app_metadata.email_otp_verified` is true,
blocking direct Database, Storage, and Realtime access before verification. Do
not deploy account verification without enabling this hook.

Terminal run updates create a durable Supabase notification-outbox record.
The `deliver-run-notifications` Inngest cron drains that outbox every two
minutes and sends analysis and model-build completion/failure emails through
Resend. Sends use the outbox ID as a Resend idempotency key, so workflow retries
do not duplicate messages.

No Resend webhook is required for sending. In production, verify delivery by
creating a fresh Google account, completing its OTP, then running one small
analysis and one model build. Confirm:

1. Resend shows the verification and completion messages as delivered.
2. The verified session's refreshed JWT has `role=authenticated`; before OTP
   the hook issues `role=anon`.
3. `notification_outbox.sent_at` is populated after the
   `deliver-run-notifications` Inngest cron runs.
4. Failed deliveries increment `delivery_attempts`; after five failures the row
   is marked `abandoned_at` so one bad recipient cannot block the queue.

References: [Resend domains](https://resend.com/docs/dashboard/domains/introduction),
[send email](https://resend.com/docs/api-reference/emails/send-email), and
[idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys),
[Google login](https://supabase.com/docs/guides/auth/social-login/auth-google),
and [custom access-token hooks](https://supabase.com/docs/guides/auth/auth-hooks/custom-access-token-hook).

## 4. Upstash Redis

Create one Redis database in the region closest to the VPS. Copy the TLS Redis
connection URL from the Connect panel; the value normally starts with
`rediss://`. Store the complete URL as `REDIS_URL` on the VPS and in the Modal
secret `kusama-redis`.

Verify from a machine with `redis-cli` without printing the password:

```bash
redis-cli -u "$REDIS_URL" ping
```

Expected result: `PONG`. Kusama uses the Redis protocol, not the Upstash REST
URL/token pair. TLS is required. See the [Upstash Redis connection guide](https://upstash.com/docs/redis/overall/getstarted).

## 5. Modal

Authenticate locally:

```bash
uv run --package kusama-api modal token new
uv run --package kusama-api modal environment create production
```

If `production` already exists, keep it. Create three untracked dotenv files:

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

Generate the connector encryption key once:

```bash
uv run --package kusama-api python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Use the same `KUSAMA_CREDENTIAL_KEY` in the API and Modal; changing it makes
previously stored connector credentials unreadable. Publish the secrets:

```bash
uv run --package kusama-api modal secret create kusama-supabase --env production --from-dotenv .secrets/modal-supabase.env --force
uv run --package kusama-api modal secret create kusama-redis --env production --from-dotenv .secrets/modal-redis.env --force
uv run --package kusama-api modal secret create kusama-connectors --env production --from-dotenv .secrets/modal-connectors.env --force
uv run --package kusama-api modal secret create kusama-composio --env production --from-dotenv .secrets/modal-composio.env --force
uv run --package kusama-api modal secret create kusama-inngest --env production --from-dotenv .secrets/modal-inngest.env --force
```

Deploy both applications:

```bash
cd apps/api
uv run modal deploy -m kusama.modal_ingestion --env production
uv run modal deploy -m kusama.modal_product --env production
cd ../..
```

The API invokes these apps through the Modal SDK, so the VPS also needs a Modal
token with access to the production environment. Put its ID and secret in
`MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`; do not copy the local Modal config
file to the server. For automated deployment, prefer a production-scoped
service user when the Modal plan supports it.

`kusama-inngest` is attached only to callback-producing Modal functions. Its
Event Key can publish wake-up events but cannot authenticate Inngest requests
to FastAPI; keep the Signing Key only on the API host. If event delivery fails,
the result remains in Supabase and `reconcile-remote-executions` republishes it.
Do not put result payloads, signed storage URLs, or credentials in Inngest
events.

References: [Modal environments](https://modal.com/docs/guide/environments),
[secrets](https://modal.com/docs/guide/secrets), and
[service users](https://modal.com/docs/guide/service-users).

### Composio connectors

Create a Composio project and put its project API key in the VPS environment
and the `kusama-composio` Modal secret. Create a Google Drive OAuth auth config
in that project and set `COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID`; Google Drive does
not currently offer a Composio managed app. Gmail can use managed auth, or set
`COMPOSIO_GMAIL_AUTH_CONFIG_ID` to use your own OAuth app and scopes.
Kusama pins manual tool execution with
`COMPOSIO_GMAIL_TOOLKIT_VERSION` and
`COMPOSIO_GOOGLEDRIVE_TOOLKIT_VERSION`; update these deliberately only after
checking the new tool input schema in a non-production Composio project.
The project key needs Tools read, Tool execution write, Sessions write,
Connected accounts read/write, and Auth configs read. A read-only Sessions
scope can list accounts but cannot create the hosted OAuth session.

Users connect from Settings. The API generates a user-scoped hosted Connect
Link and stores only the Composio connected-account ID. Approved Drive imports
execute in Modal and become immutable Parquet dataset versions. Gmail delivery
runs directly in the durable Inngest worker because it is an external action,
not compute; it remains an explicit audited `connector.action` and has its own
per-account quota. Add the Vercel URL as the auth callback allowed by your OAuth
apps. See [Composio authentication](https://docs.composio.dev/docs/authentication)
and [direct tool execution](https://docs.composio.dev/docs/tools-direct/executing-tools).

## 6. Oracle VPS

The supplied production files are ARM64-compatible and intentionally run only
two containers: `api` and `caddy`.

### Network and DNS

In OCI, give the instance a reserved public IP. In the subnet security list or
network security group allow stateful TCP ingress:

- Port 22 from your current public IP `/32`.
- Ports 80 and 443 from `0.0.0.0/0` and, if enabled, `::/0`.

Point the `api.example.com` A record to the reserved public IP. Caddy can issue
TLS certificates only after DNS resolves and ports 80/443 reach the VM.

### Connect over SSH

For an Ubuntu image:

```bash
chmod 400 ~/.ssh/oracle-kusama.key
ssh -i ~/.ssh/oracle-kusama.key ubuntu@VPS_PUBLIC_IP
```

Optional `~/.ssh/config` entry on your computer:

```sshconfig
Host kusama-vps
  HostName VPS_PUBLIC_IP
  User ubuntu
  IdentityFile ~/.ssh/oracle-kusama.key
  IdentitiesOnly yes
```

Then connect with `ssh kusama-vps`. Oracle's default user is `ubuntu` for an
Ubuntu image and `opc` for Oracle Linux.

### Harden and install Docker

First update the VM and firewall. Keep the current SSH session open until a
second session proves the firewall and SSH configuration work:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y ca-certificates curl git ufw
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
```

Install Docker Engine and the Compose plugin from Docker's official Ubuntu
repository:

```bash
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

These commands follow the current [Docker Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/). Verify:

```bash
sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu
docker --version
docker compose version
```

Log out and reconnect after `usermod`. Disable SSH password and root login only
after key login works in a second terminal. Create
`/etc/ssh/sshd_config.d/99-kusama.conf` with:

```text
PasswordAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
```

Then validate before reload:

```bash
sudo sshd -t && sudo systemctl reload ssh
```

### Give the VPS read-only repository access

For a private repository, generate a dedicated key on the VPS:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_kusama -C kusama-vps-deploy
cat ~/.ssh/github_kusama.pub
```

Add the printed public key in GitHub -> repository Settings -> Deploy keys with
write access disabled. Add this VPS configuration:

```sshconfig
Host github.com
  HostName github.com
  User git
  IdentityFile ~/.ssh/github_kusama
  IdentitiesOnly yes
```

Accept GitHub's host key only after comparing the fingerprint with GitHub's
published SSH fingerprints, then clone:

```bash
sudo mkdir -p /opt/kusama
sudo chown ubuntu:ubuntu /opt/kusama
git clone git@github.com:rishavnandi/kusama.git /opt/kusama/repo
```

### Configure and start production

Create the VPS environment file outside the checkout:

```bash
cp /opt/kusama/repo/deploy/vps.env.example /opt/kusama/.env
chmod 600 /opt/kusama/.env
nano /opt/kusama/.env
```

Fill every non-optional value. Do not set `INNGEST_DEV` in production. Start:

```bash
cd /opt/kusama/repo
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml up -d --build
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml ps
curl --fail https://api.example.com/health
```

The expected response is `{"status":"ok"}`. Only Caddy publishes host ports;
FastAPI port 8000 remains private on the Compose network. Caddy automatically
manages HTTPS and flushes streamed responses without buffering.

Useful operations:

```bash
cd /opt/kusama/repo
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml logs -f --tail=200 api
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml logs -f --tail=100 caddy
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml restart api
docker compose --env-file /opt/kusama/.env -f deploy/compose.production.yaml pull
```

Create periodic OCI boot-volume backups and keep deployment reproducible.
Oracle may reclaim Always Free A1 instances it classifies as idle, so backups
and the checked-in deployment files are part of recovery.

References: [OCI Linux SSH](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/connect-to-linux-instance.htm),
[Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm),
and [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https).

## 7. Inngest Cloud

Create or select a production Inngest environment. Create an Event Key and get
the environment Signing Key. Put both in the FastAPI environment as
`INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY`. Put only the Event Key in the
Modal `kusama-inngest` secret.

After the public API is healthy, open Inngest Cloud -> Apps -> Sync new app and
enter:

```text
https://api.example.com/api/inngest
```

The app ID is `kusama`. Confirm that dataset ingestion, run execution,
reconciliation, and notification functions appear. Resync this URL after any
deployment that changes Inngest function definitions. The supplied GitHub
workflow performs this resync through Inngest's REST API after its health check;
the dashboard procedure is the first-deploy/manual fallback. Production does
not run the Inngest Docker image or Dev Server.

The Event Key authenticates events sent by FastAPI and Modal. The Signing Key
authenticates requests between Inngest Cloud and the serve endpoint; both are
required on FastAPI, while Modal must never receive the Signing Key. Confirm
that `complete-remote-execution`, `reconcile-remote-executions`, and both
persisted cancellation functions appear after sync.

References: [Inngest apps and syncing](https://www.inngest.com/docs/apps) and
[Python environment variables](https://www.inngest.com/docs/reference/python/overview/env-vars).
For automation, create an Inngest Cloud API key from the profile menu -> API
Keys and store it in GitHub as `INNGEST_API_KEY`.

## 8. Vercel

Create two Vercel projects from the same Git repository. Reuse an earlier test
project only if its Root Directory and role match one of these projects.

### FastAPI project

Configure Root Directory `apps/api`, Framework Preset **Other**, no build or
output command, and production branch `main`. Because the project root is the
API subdirectory, Vercel installs the pinned `requirements.txt` and reads
`.python-version`; `app.py` exports the ASGI application. Regenerate the
manifest from the repository root after changing Python dependencies:

```bash
uv export --package kusama-api --no-dev --no-emit-package kusama-api \
  --no-hashes --output-file apps/api/requirements.txt
```

Add every server variable from `deploy/vps.env.example` except `API_DOMAIN`.
At minimum this includes Supabase server keys, Inngest Event and Signing Keys,
OpenAI, Modal, Upstash, connector, billing, admin, and observability values.
Set these topology-specific values:

```text
WEB_URL=https://app.example.com
KUSAMA_INGESTION_BACKEND=modal
MODAL_ENVIRONMENT=production
```

Never run migrations in a Vercel build. Apply them first with the Supabase CLI
or production workflow. Attach `api.example.com`, verify `/health`, then sync
`https://api.example.com/api/inngest` in Inngest Cloud. Disable production
Deployment Protection for the API or configure Inngest's Vercel protection
bypass; otherwise Inngest cannot invoke the serve endpoint. In Vercel Project
Settings, enable automatic System Environment Variables so
`VERCEL_GIT_COMMIT_SHA` reaches FastAPI; the production workflow verifies that
exact revision before syncing Inngest.

### Next.js project

Configure Framework Preset **Next.js**, Root Directory `apps/web`, install
command `bun install --frozen-lockfile`, build command `bun run build`, and
production branch `main`. Add:

```text
NEXT_PUBLIC_SUPABASE_URL=https://PROJECT_REF.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=...
NEXT_PUBLIC_APP_URL=https://app.example.com
NEXT_PUBLIC_API_URL=https://api.example.com
```

`NEXT_PUBLIC_SUPABASE_STORAGE_URL` is normally unnecessary. Do not add any
service-role, OpenAI, Inngest, Modal, Redis, connector, or Stripe secret to the
web project. Attach `app.example.com` and redeploy after changing a
`NEXT_PUBLIC_` value because it is embedded at build time.

See [Vercel FastAPI](https://vercel.com/docs/frameworks/backend/fastapi),
[Python runtime](https://vercel.com/docs/functions/runtimes/python),
[monorepos](https://vercel.com/docs/monorepos), and
[environment variables](https://vercel.com/docs/environment-variables).

### VPS alternative

Sections 6 and 10 describe the Oracle VM path. Its public API contract is the
same, but do not run the same production API behind both Vercel and the VPS:
Inngest must sync exactly one `/api/inngest` endpoint.

## 9. Plan entitlements and Stripe

Free and Pro have the same product capabilities. The database enforces only
capacity and abuse-protection limits:

| Plan | Monthly fee | Owned workspaces | Active projects |
| --- | ---: | ---: | ---: |
| Free | $0 | 1 | 1 |
| Pro | $20 + metered compute | 5 | 5 |
| Admin | Internal | Unlimited | Unlimited |

Free additionally permits 5 compute runs/day, one active run, CPU-only compute
up to 1 core/2 GiB/120 seconds, and 20 agent turns/day with a 45-second turn
timeout. Pro permits 100 runs/day, three active runs, the published CPU/GPU
catalog up to 3,600 seconds, and 250 agent turns/day. Postgres enforces these
actor-scoped limits atomically; Modal enforces the selected hard runtime and
the API records external execution IDs so cancellation terminates containers.
Redis is used for live logs, not as the durable quota authority.

Set `KUSAMA_ADMIN_EMAILS=owner@your-domain.example` on the API host for the
internal owner account. Authentication idempotently provisions that account as
`admin`; admin accounts bypass workspace, project, run, chat, and budget quotas,
but still retain technical per-run safety ceilings. Keep this allowlist limited
to addresses you control. Removing an address revokes its admin override on the
next authenticated request and restores its underlying paid or Free entitlement.

To enable upgrades, create a Stripe product named `Kusama Pro` with one
recurring USD price of `$20 / month`. Then create a Billing Meter with event
name `kusama_compute_microusd`, Sum aggregation, customer payload key
`stripe_customer_id`, and value payload key `value`. Attach a second monthly
metered price whose unit amount is `$0.000001`; each unit is one micro-dollar of
Kusama compute. Put the base Price ID in `STRIPE_PRICE_ID`, the metered Price ID
in `STRIPE_COMPUTE_PRICE_ID`, and the event name in
`STRIPE_COMPUTE_METER_EVENT_NAME`. The repository's
`scripts/setup-stripe-sandbox.py` creates this catalog idempotently in test
mode; create the live catalog separately and never reuse test Price IDs.

Put the restricted live secret key in `STRIPE_SECRET_KEY` and the endpoint's
signing secret in `STRIPE_WEBHOOK_SECRET` on the API host. Set
`STRIPE_LIVEMODE=false` in local/test environments and `true` in production.
Checkout adds both prices to one subscription; the webhook grants Pro only
when the subscription contains exactly those configured live Price IDs.

Create a Stripe webhook destination at:

```text
https://api.example.com/billing/webhooks/stripe
```

Subscribe it to:

```text
customer.subscription.created
customer.subscription.updated
customer.subscription.deleted
customer.subscription.paused
customer.subscription.resumed
```

The API verifies the raw request and `Stripe-Signature`, stores account and
subscription identifiers, and treats only `active` or `trialing` subscriptions
as Pro. Cancellation, delinquency, incomplete checkout, and paused billing
fall back to Free limits. Checkout copies the user/workspace identifiers to
Subscription metadata so later subscription events update the same account.
Webhook updates are idempotent, reject the wrong Stripe mode, ignore stale
events, and cannot downgrade a replacement subscription when an older
subscription is later cancelled. The entitlement and billing RPCs are
service-role only; never expose `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, or
the Supabase service-role key to the web app.

For production, use a restricted Stripe key that can read/write Customers,
Checkout Sessions, Billing Portal Sessions, Subscriptions, and Meter Events,
and read Products/Prices. Configure the Customer Portal to allow subscription
cancellation but not arbitrary product switching: Kusama accepts Pro only for
the exact configured price pair. Keep the webhook destination public even when
the rest of the API uses deployment protection, and use the signing secret from
that exact live endpoint—not the Stripe CLI listener secret.

After configuration, use Stripe test mode first: complete Checkout, confirm
`public.account_entitlements` changes to `pro`/`active`, create up to five
resources, and complete a short CPU run. Confirm `public.run_compute_usage`
contains its immutable runtime/resource/rate snapshot and
`public.billing_usage_outbox.reported_at` becomes non-null after the Inngest
meter reporter runs. The customer charge is selected CPU cores, selected memory
GiB, and selected GPU rate multiplied by GPU count and worker-reported
execution seconds, then a 5% service margin. Values are sent as whole
micro-dollars with the run ID as both the durable outbox key and Stripe
meter-event identifier. A database claim lease prevents concurrent reporters
from sending the same event, and failed deliveries stop before Stripe's
24-hour meter-event deduplication window expires so ambiguous events can be
reconciled manually rather than risking a duplicate charge. Free and admin runs
retain provider-cost records but do not create Stripe events; unsuccessful runs
are not customer billed. Cancel the subscription and confirm the next webhook
restores Free limits. Existing resources are not deleted on downgrade; creation
is blocked until usage is back within the active plan limit.

Before accepting live payments, repeat the smoke test with a live $20 catalog
and a controlled customer, verify Checkout tax/currency behavior for the target
markets, configure invoice/customer emails, and enable Stripe account alerts.
The API's Inngest endpoint must remain synced because the metered-usage reporter
runs every two minutes; alert on outbox rows that remain unreported.

When published compute rates change, insert new rows in
`public.compute_resource_prices` with a future `effective_at`; never update old
rows. Periodically compare the immutable provider-cost ledger with Modal's
billing report before closing invoices. Modal reports can arrive with a delay,
so reconciliation is a back-office check rather than the request-time source of
truth.

References: [Stripe subscription webhooks](https://docs.stripe.com/billing/subscriptions/webhooks),
[Stripe billing meters](https://docs.stripe.com/billing/subscriptions/usage-based/meters/configure),
[recording meter events](https://docs.stripe.com/billing/subscriptions/usage-based/recording-usage-api),
[metadata propagation](https://docs.stripe.com/metadata), and
[webhook signature verification](https://docs.stripe.com/webhooks/signature), and
[Modal billing reports](https://modal.com/docs/guide/billing).

## 10. GitHub production deployment

`.github/workflows/deploy-production.yml` runs after successful `ci` on `main`,
or manually. It applies Supabase migrations and deploys both Modal apps. With
`API_DEPLOYMENT_TARGET=vercel`, both Vercel projects deploy from that same push
through Git integration; the workflow waits for the API health check and then
syncs Inngest. With `API_DEPLOYMENT_TARGET=vps` (or unset), it updates the VPS
before the same health check and sync.

Create a protected GitHub Environment named `production`; add required
reviewers if desired. Add these environment secrets:

```text
SUPABASE_ACCESS_TOKEN
SUPABASE_DB_PASSWORD
SUPABASE_PROJECT_ID
MODAL_TOKEN_ID
MODAL_TOKEN_SECRET
INNGEST_API_KEY
VPS_SSH_HOST
VPS_SSH_USER
VPS_SSH_PRIVATE_KEY
VPS_SSH_KNOWN_HOSTS
```

The four `VPS_*` secrets are needed only for the VPS target. They may be omitted
for Vercel. For both targets, add:

Add the non-secret environment variable:

```text
API_BASE_URL=https://api.example.com
API_DEPLOYMENT_TARGET=vercel
```

Use `API_DEPLOYMENT_TARGET=vps` for the Oracle path. Configure both Vercel
projects' production Git integration before enabling the `vercel` target; the
workflow intentionally does not hold a Vercel token because deployment is
owned by Vercel's Git integration.

On GitHub Free, environment secrets for private repositories are unavailable;
use repository secrets instead or upgrade the repository plan. The workflow
references the same `secrets.*` names in either case.

Use a separate GitHub-to-VPS key from the VPS-to-GitHub deploy key:

```bash
ssh-keygen -t ed25519 -f kusama-github-actions -C kusama-github-actions
ssh-copy-id -i kusama-github-actions.pub kusama-vps
ssh-keyscan -H VPS_PUBLIC_IP
```

Put the private key contents in `VPS_SSH_PRIVATE_KEY`, the verified `ssh-keyscan`
line in `VPS_SSH_KNOWN_HOSTS`, `ubuntu` in `VPS_SSH_USER`, and the IP in
`VPS_SSH_HOST`. Verify the host fingerprint through a trusted channel before
saving it; `ssh-keyscan` alone does not authenticate the host.

For Modal automation, create a token restricted to the production environment
when supported. For Supabase, create a personal access token with the minimum
project access needed. Rotate deployment credentials after suspected exposure.

## 11. Production smoke test and rollback

After first deployment:

1. `curl https://api.example.com/health` returns 200.
2. Inngest shows the `kusama` app and all functions.
3. Sign in with a new Google account and confirm the default Free entitlement reports one
   workspace and one active project; attempts to create another return 409.
4. Upload a small CSV; it progresses from `processing` to `ready` without a
   refresh and the Inngest run succeeds.
5. Open dataset chat, ask a dataset-related question, and verify streamed tool
   status plus the final answer.
6. Run SQL preview and a small transform.
7. Train a tiny model; verify Modal execution, Upstash live logs, artifacts,
   registry entry, and prediction.
8. Select/register/promote/rollback and verify queued/running/terminal statuses
   update without refreshing the browser.
9. Connect a disposable Drive/Gmail account, import a tiny CSV, send a test
   analysis email, then revoke and delete those Composio connected accounts.
10. Archive a disposable project and verify it disappears from the catalog.
11. In Stripe test mode, complete a Pro Checkout and verify the same account can
   create up to five owned workspaces and five active projects total.

If a release fails, redeploy the previous Git commit for the API and Modal.
Use a new compensating Supabase migration; never edit an already-applied
migration. To redeploy an earlier application revision, open the **deploy
production** workflow, choose **Run workflow**, and enter the full SHA of an
earlier commit on `main` in `revision`. The workflow rejects revisions that are
not ancestors of `main`. See [operations.md](operations.md) for incident and
data rollback rules.
