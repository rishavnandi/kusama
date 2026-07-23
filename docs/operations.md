# Kusama operations

## Release gate

Run API tests and lint, the web typecheck/lint/build, `supabase db reset`, and
`supabase test db`. Deploy the ingestion and product Modal applications before
enabling their feature flags. Modal cloud execution is a separate smoke test
because local Supabase is not reachable from Modal.

## Health and telemetry

`GET /health` is the load-balancer liveness endpoint. Sentry captures API and
workflow failures when `SENTRY_DSN` is configured. PostHog is initialized only
when `POSTHOG_API_KEY` is present and must receive identifiers and event
metadata, never raw dataset rows, prompts, credentials, or prediction inputs.
The production dashboard should alert on failed/cancelled run rate, ingestion
latency, training latency, prediction error/latency, schema failures, outbox
backlog, and workspace budget rejections.

Modal completion is database-backed. Alert when `remote_executions` has an
unconsumed terminal row older than five minutes or an active row past
`expires_at`. `reconcile-remote-executions` runs every minute and should publish
`kusama/remote.completed` or cancel the provider call. Never manually mark a
row consumed: replay the deterministic completion event, then inspect the
corresponding Inngest run and resource terminal state. The Modal Event Key is a
wake-up credential; rotate it without changing persisted completion tokens.

## Database and storage

Supabase migrations are forward-only and replayed in CI. Enable hosted daily
backups and point-in-time recovery before production traffic. Dataset and
artifact buckets are private; lifecycle policies may archive old logs but must
not rewrite or overwrite immutable run artifacts. Restore drills should verify
RLS, manifests, lineage, and signed downloads in a non-production project.

## Rollback

Application rollback means redeploying the previous API/web revisions. Schema
rollbacks use a new compensating migration; never edit an applied migration.
Model rollback is a normal `deployment.promote` command with action
`rolled_back`, so deployment history and active-version invalidation remain
auditable. Disable a risky surface with `public.feature_flags` before rolling
back infrastructure.

## Incident priorities

1. Revoke exposed prediction keys or connector credentials.
2. Disable affected feature flags and stop new durable dispatches.
3. Preserve run IDs, Inngest history, archived logs, and Sentry event IDs.
4. Repair terminal state through idempotent RPCs; never patch a successful
   artifact or model version in place.
5. Reconcile usage and notification outboxes after service recovery.
