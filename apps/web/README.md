# Kusama web

Next.js frontend for Kusama, initialized from the shadcn `b1GKycDkR` preset.

```bash
bun install
bun dev
```

Open [http://localhost:3000](http://localhost:3000). The app includes:

- `/` — landing page
- `/overview` — active project catalog and activity
- `/datasets/[versionId]` — authorized dataset explorer
- `/analysis/[versionId]` — dataset analysis workspace
- `/datasets/new` — working CSV and Parquet import flow
- `/datasets/:versionId` — persisted preview, schema, health, history, and SQL

The working dataset routes require the FastAPI and local Supabase services
described in the repository root README. The original showcase routes continue
to use mock data.

Run `bun run lint`, `bun run typecheck`, and `bun run build` before handing off changes.
