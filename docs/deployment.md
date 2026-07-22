# Kusama development and production deployment

Last verified: 2026-07-23.

This is the canonical runbook for the current repository. Production uses
Vercel for the Next.js frontend, an ARM64 Oracle Cloud VM for the FastAPI API,
Supabase for Auth/Postgres/Storage/Realtime, Inngest Cloud for durable
workflows, Modal for compute, and Upstash Redis for live run logs.

```text
Browser -> Vercel web -> Caddy on Oracle VPS -> FastAPI
              |                    |              |
              +------ Supabase ----+              +-- Inngest Cloud
                                                   +-- Modal
                                                   +-- Upstash Redis
                                                   +-- OpenAI
```

Do not run Supabase, Redis, or Inngest on the VPS in production. The VPS only
runs Caddy and the API. Modal handles ingestion, isolated Python, training,
Drive/Postgres imports, and prediction compute; the durable API worker handles
Gmail actions directly.

### Why the API does not run on Vercel

Vercel can host FastAPI, and Inngest supports Vercel endpoints, but the current
Kusama API is not a safe serverless deployment. Its Inngest steps wait for Modal
training and connector jobs configured for up to 3,600 seconds. Vercel Fluid
Compute currently allows 300 seconds on Hobby, 800 seconds on standard Pro, or
up to 1,800 seconds in the Pro/Enterprise extended-duration beta. A platform
timeout can therefore occur while Modal is still running, before Inngest has
persisted the step result, which risks a retry spawning duplicate compute.

Keep the frontend on Vercel and the API/Inngest serve endpoint on the VPS. Do
not create a second Vercel project for `apps/api` with the current execution
model. Moving the API later requires first changing remote execution into a
detached protocol: persist the Modal call ID, return/checkpoint promptly, then
resume from a webhook or bounded status-check step. Only after that change
should the API be reevaluated for Vercel.

The detached design is viable and should use an event-triggered completion
function rather than holding the original request open:

1. An Inngest step spawns Modal and atomically records the Modal call ID.
2. The step returns immediately, leaving the run in `running` state.
3. Modal stores its bounded result (or failure) in Supabase, then sends a
   `kusama/remote.completed` event to Inngest containing only the run and call
   IDs. Do not put artifacts or credentials in the event.
4. A separate idempotent Inngest function validates both IDs, loads the stored
   result, records metered runtime, and finalizes the run.
5. A delayed timeout function cancels the recorded Modal call if the run is
   still active. A reconciliation cron republishes completion events whose DB
   result exists but whose callback was lost.

This avoids the documented `wait_for_event` early-event race and makes retries
safe: the database result and call ID are the source of truth, while the event
is only a wake-up signal. Apply the same protocol to ingestion stages before
moving the API to Vercel; changing training alone is insufficient.

References: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python),
[Vercel function limits](https://vercel.com/docs/functions/limitations),
[Vercel 30-minute functions](https://vercel.com/changelog/vercel-functions-can-now-run-up-to-30-minutes),
and [Inngest on Vercel](https://www.inngest.com/docs/deploy/vercel).

## 1. Secrets and domains

Use two DNS names:

- `app.example.com`: Vercel frontend.
- `api.example.com`: Oracle VPS public IP.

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

Install dependencies from the repository root:

```bash
bun install --cwd apps/web --frozen-lockfile
uv sync --locked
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
uv run --package kusama-api uvicorn kusama.api:app --reload --host 127.0.0.1 --port 8000
```

Do not set `INNGEST_EVENT_KEY` or `INNGEST_SIGNING_KEY` for local development.
`KUSAMA_INGESTION_BACKEND=local` is required because Modal cannot reach the
Docker-only local Supabase endpoint.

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
NEXT_PUBLIC_API_URL=http://localhost:8000 \
bun run --cwd apps/web dev
```

Open `http://localhost:3000/signup`. Local Supabase disables email confirmation
for a faster development loop; production should keep it enabled.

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

### Local checks

```bash
uv run --package kusama-api pytest apps/api/tests
uv run --package kusama-api ruff check apps/api/src apps/api/tests
apps/web/node_modules/.bin/supabase test db
bun run --cwd apps/web typecheck
bun run --cwd apps/web lint
bun run --cwd apps/web build
```

For the browser upload/chat test, keep all four services running and use:

```bash
KUSAMA_LIVE_E2E=1 bun run --cwd apps/web test:e2e -- --project=desktop tests/dataset-import.spec.ts
```

### Test local UI with cloud Modal

Use a non-production hosted Supabase project. Point the local API and web app
at that same hosted project, deploy Modal into a `dev` environment, set
`MODAL_ENVIRONMENT=dev`, `KUSAMA_INGESTION_BACKEND=modal`, and provide Modal
credentials to the API. Keep the local Inngest Dev Server. This exercises real
Modal compute without exposing local Supabase to the internet.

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
`datasets` and `artifacts` buckets, RLS policies, RPCs, and Realtime policies.

In Authentication -> URL Configuration:

- Set Site URL to `https://app.example.com`.
- Add `https://app.example.com/**` to Redirect URLs.
- Add localhost only to a non-production project.

In Authentication -> Providers -> Email, enable **Confirm email** and configure
a production SMTP provider. Replace the **Confirm signup** email template link
with this token-hash route (substitute your real web domain):

```html
<a href="{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}">
  Confirm email
</a>
```

The included `/auth/confirm` route verifies the one-time signup token on the
server, establishes the session, and redirects to `/overview`. Keep the default
Supabase SMTP service for testing only; it is rate-limited and not intended for
production delivery.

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
the environment Signing Key. Put them only in `/opt/kusama/.env` as
`INNGEST_EVENT_KEY` and `INNGEST_SIGNING_KEY`.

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

The Event Key authenticates events sent by Kusama. The Signing Key authenticates
requests between Inngest Cloud and the serve endpoint; both are required.

References: [Inngest apps and syncing](https://www.inngest.com/docs/apps) and
[Python environment variables](https://www.inngest.com/docs/reference/python/overview/env-vars).
For automation, create an Inngest Cloud API key from the profile menu -> API
Keys and store it in GitHub as `INNGEST_API_KEY`.

## 8. Vercel

Create exactly one Vercel project for the web app. If an earlier test project
already points at this repository, either reuse it after correcting its Root
Directory or delete it in Vercel Project Settings before creating the final
project. Import the GitHub repository and configure:

- Framework preset: Next.js.
- Root Directory: `apps/web`.
- Install command: `bun install --frozen-lockfile`.
- Build command: `bun run build`.
- Production branch: `main`.

Add these Production environment variables:

```text
NEXT_PUBLIC_SUPABASE_URL=https://PROJECT_REF.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=...
NEXT_PUBLIC_API_URL=https://api.example.com
```

`NEXT_PUBLIC_SUPABASE_STORAGE_URL` is normally unnecessary; set it only when
Supabase gives the project a distinct/custom Storage origin. Do not add the
service-role key, OpenAI key, Inngest keys, Modal token, Redis URL, or connector
key to Vercel. Those remain on the VPS or their relevant managed service. The
Vercel project does not need `INNGEST_EVENT_KEY` or `INNGEST_SIGNING_KEY`
because `/api/inngest` is served by `api.example.com`, not by Next.js.

Attach `app.example.com` in Vercel Domains, update DNS as instructed, and
redeploy after changing any `NEXT_PUBLIC_` value because it is embedded at build
time. See [Vercel monorepos](https://vercel.com/docs/monorepos) and
[environment variables](https://vercel.com/docs/environment-variables).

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

Set `KUSAMA_ADMIN_EMAILS=rishavnandi2@gmail.com` on the API host for the
internal owner account. Authentication idempotently provisions that account as
`admin`; admin accounts bypass workspace, project, run, chat, and budget quotas,
but still retain technical per-run safety ceilings. Keep this allowlist limited
to addresses you control.

To enable upgrades, create a Stripe product named `Kusama Pro` with one
recurring USD price of `$20 / month`. Then create a Billing Meter with event
name `kusama_compute_microusd`, Sum aggregation, customer payload key
`stripe_customer_id`, and value payload key `value`. Attach a second monthly
metered price whose unit amount is `$0.000001`; each unit is one micro-dollar of
Kusama compute. Put the base Price ID in `STRIPE_PRICE_ID`, the metered Price ID
in `STRIPE_COMPUTE_PRICE_ID`, and the event name in
`STRIPE_COMPUTE_METER_EVENT_NAME`. Put the restricted production secret key in
`STRIPE_SECRET_KEY` and webhook signing secret in `STRIPE_WEBHOOK_SECRET` on the
VPS. Checkout adds both prices to one subscription.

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

After configuration, use Stripe test mode first: complete Checkout, confirm
`public.account_entitlements` changes to `pro`/`active`, create up to five
resources, and complete a short CPU run. Confirm `public.run_compute_usage`
contains its immutable runtime/resource/rate snapshot and
`public.billing_usage_outbox.reported_at` becomes non-null after the Inngest
meter reporter runs. The customer charge is selected CPU cores, selected memory
GiB, and selected GPU rate multiplied by GPU count and worker-reported
execution seconds, then a 5% service margin. Values are sent as whole
micro-dollars with the run ID as both the durable outbox key and Stripe
meter-event identifier. Free and admin
runs retain provider-cost records but do not create Stripe events; unsuccessful
runs are not customer billed. Cancel the subscription and confirm the next
webhook restores Free limits. Existing resources are not deleted on downgrade;
creation is blocked until usage is back within the active plan limit.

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

`.github/workflows/deploy-production.yml` runs after a successful `ci` workflow
on `main`, or manually. It applies Supabase migrations, deploys both Modal apps,
then updates the VPS and checks the public health endpoint. Vercel deploys from
the same `main` push through its Git integration.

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

Add the non-secret environment variable:

```text
API_BASE_URL=https://api.example.com
```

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
3. Create an account and confirm the default Free entitlement reports one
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
