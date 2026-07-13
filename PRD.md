# Kusama Product Requirements Document

## 1. Product Summary

Kusama is an agent-native data analysis and machine-learning studio. Users can upload or connect datasets, inspect them through a Palantir-style dataset interface, perform reproducible analysis through chat, configure and train models through chat or forms, compare experiments, register model versions, and expose predictions through an API.

The visual interface and agent are two control surfaces over the same typed backend commands and durable workflows.

## 2. Problem

Building a useful model from a business dataset currently requires moving between storage, notebooks, profiling tools, training scripts, experiment trackers, deployment infrastructure, and monitoring systems. Existing enterprise platforms are powerful but expensive and difficult for small teams, while chat-based analysis products often hide generated work and provide weak reproducibility.

Kusama should provide a coherent path from dataset to deployed model while preserving the code, dataset version, configuration, metrics, artifacts, and execution history behind every result.

## 3. Target Users

- Data-aware founders and operators without a dedicated ML platform team
- Analysts who want to progress from exploration to predictive models
- Data scientists who need a lightweight, reproducible tabular modeling workflow
- Developers building data products and prediction-backed applications

## 4. Product Principles

- Chat and UI must invoke the same backend commands.
- The LLM plans and explains; deterministic tools perform computation.
- Every result must be reproducible and linked to a dataset version.
- Generated code must execute in an isolated environment.
- Postgres is the source of truth for metadata; object storage holds large artifacts.
- Long-running work must be asynchronous, observable, retryable, and cancellable.
- Expensive or destructive agent actions require confirmation.
- The MVP prioritizes tabular data and one complete path over broad model support.

## 5. Core User Journey

1. A user creates a workspace and project.
2. The user uploads a CSV or Parquet file.
3. Kusama validates, normalizes, profiles, and versions the dataset.
4. The user explores rows, schema, distributions, health, history, and lineage.
5. The user asks an analytical question or runs an analysis from the interface.
6. Kusama produces a typed plan, executes SQL or Python, and returns tables, charts, code, and an explanation.
7. The user selects a target and configures training through chat or a visual wizard.
8. Kusama trains candidate models and streams progress and logs.
9. The user compares metrics, plots, latency, and model candidates.
10. The user registers the selected model and publishes a prediction endpoint.

## 6. Functional Requirements

### 6.1 Workspaces and Projects

- Create workspaces and projects.
- Invite members and assign owner, editor, or viewer roles.
- Isolate all project data with row-level security.
- Maintain project activity and audit history.

### 6.2 Dataset Ingestion

- Upload CSV and Parquet files using resumable uploads.
- Store original files in private object storage.
- Validate file type, size, encoding, row shape, and basic safety constraints.
- Convert supported inputs to immutable normalized Parquet versions.
- Infer column names, logical types, nullability, cardinality, and summary statistics.
- Generate a bounded row sample for fast preview.
- Track ingestion status, errors, runtime, and dataset lineage.

### 6.3 Dataset Studio

The dataset view should follow the dense, operational style shown in the Palantir references.

- Virtualized tabular preview with stable column sizing
- Column search, sorting, filtering, visibility controls, and pagination
- Column type and null percentage in headers
- Metadata sidebar with location, size, version, timestamps, and owner
- Preview, Schema, Health, History, Compare, Analysis, and Lineage tabs
- Column distributions, missingness, duplicate and outlier indicators
- SQL console operating against the selected immutable dataset version
- Ability to save a query or transformation as a new dataset version
- Clear links between source datasets, transformations, analyses, and models

Large datasets must not be loaded fully into the browser or application Postgres database. DuckDB should query CSV or Parquet files in compute workers, while Postgres stores metadata and bounded previews.

### 6.4 Analysis Workspace

- Chat panel paired with an inline result surface
- Results may contain markdown, tables, Plotly charts, downloadable files, SQL, or Python
- Agent must produce a validated analysis plan before execution
- User confirmation for expensive, externally connected, or mutating operations
- Run generated code in an isolated Modal Sandbox
- Record prompt, plan, generated code, dataset version, environment, logs, runtime, cost, outputs, and explanation
- Allow users to save an analysis, rerun it, or create a transformed dataset
- Provide code viewing initially; editable Monaco integration is deferred

### 6.5 Model Studio

The visual training workflow and chat workflow must produce the same `TrainingConfig` command.

- Binary classification in the MVP
- Dataset and target selection
- Included and excluded feature columns
- Train/validation/test split configuration
- Evaluation metric selection
- Training quality preset
- Time and compute limits
- Candidate model exclusions
- Probability output option
- Configuration review and cost confirmation
- Start, cancel, retry, and inspect training runs

Regression is the next supported problem type. Multiclass classification and forecasting follow after the core workflow is stable.

### 6.6 Training and Experiments

- Run trusted training pipelines as Modal Functions
- Use AutoGluon for initial tabular AutoML with scikit-learn metrics
- Stream logs and progress while training
- Persist configuration, dataset version, package environment, candidate models, metrics, and artifacts
- Compare multiple experiments in one view
- Select and register a candidate model version

Initial metrics and artifacts:

- Accuracy and balanced accuracy
- Precision, recall, and F1
- ROC-AUC and PR-AUC where applicable
- Log loss, Brier score, and calibration error
- Confusion matrix
- ROC and precision-recall curves
- Calibration curve
- Feature importance
- Candidate model leaderboard
- Training duration and prediction latency

Metric values belong in Postgres. Plot JSON, rendered images, logs, reports, and model binaries belong in object storage.

### 6.7 Model Registry and Deployment

- Register immutable model versions with input and output schemas
- Promote one model version as active for a deployment
- Publish a stable prediction URL
- Validate prediction requests using generated Pydantic schemas
- Return prediction, probabilities where applicable, model version, and latency
- Record deployment history and prediction errors

The MVP should use one shared inference application that routes by deployment ID. Dedicated infrastructure per model is explicitly deferred.

### 6.8 Agent and MCP

OpenAI is the LLM provider. PydanticAI supplies typed agent behavior, dependency injection, tool validation, and structured outputs.

Kusama exposes narrow MCP tools:

- `list_datasets`
- `inspect_dataset`
- `create_analysis`
- `create_dataset_version`
- `configure_training_run`
- `start_training_run`
- `get_training_status`
- `compare_experiments`
- `register_model`
- `deploy_model`
- `predict`

The agent must not receive unrestricted database, infrastructure, or shell access. MCP tools enforce authentication, workspace authorization, validation, idempotency, cost limits, and approval requirements.

Composio-based external connectors are deferred until file upload and the internal workflow are complete.

### 6.9 Notifications and Billing

- Resend sends workspace invitations and selected run completion or failure notifications.
- Supabase Auth generates and manages authentication actions and tokens.
- Stripe manages subscriptions and future compute-credit allowances.
- Inngest initiates application notifications after durable workflow outcomes.

## 7. System Architecture

### Frontend

- Next.js and TypeScript
- shadcn/ui
- TanStack Table for virtualized dataset previews
- Plotly for interactive charts
- Bun for package management and scripts

### API and Agent

- FastAPI application API
- Pydantic request, command, and response schemas
- PydanticAI with OpenAI
- Kusama MCP server
- uv for Python dependency management

### Data Platform

- Supabase Postgres for application and ML metadata
- Supabase Auth for identities and sessions
- Supabase Storage for datasets, artifacts, reports, and models
- Supabase Realtime for durable run-status changes
- Row-level security on all exposed project tables and private storage buckets

### Workflow and Compute

- Inngest for durable workflows, retries, cancellation, concurrency, timeouts, and notifications
- Modal Sandboxes for agent-generated or otherwise untrusted code
- Modal Functions for trusted profiling, transformation, and training pipelines
- Modal endpoints or a shared inference application for prediction serving

### Data and ML Runtime

- DuckDB for SQL over CSV and Parquet
- Polars for transformations and profiling
- scikit-learn for metrics and baseline utilities
- AutoGluon for initial tabular AutoML
- joblib initially for model serialization, with ONNX considered when portability is required

### Ephemeral Infrastructure

Redis is not a job queue or source of truth. It provides:

- Redis Streams for replayable live run logs
- Rate limiting
- Short-lived distributed locks
- Temporary agent and run state with TTLs
- Model and schema metadata caching
- Optional bounded inference-result caching

### Supporting Services

- Resend for transactional product email
- Stripe for billing
- Sentry for errors and performance monitoring
- PostHog for product analytics and feature flags

## 8. Primary Workflows

### Dataset Ingestion

```text
Upload file to Supabase Storage
-> create dataset version
-> emit dataset.uploaded
-> Inngest starts ingestion
-> Modal validates and converts to Parquet
-> DuckDB and Polars profile the dataset
-> write schema, sample, and metadata to Postgres
-> publish ready or failed status
```

### Agent Analysis

```text
User asks a question
-> PydanticAI produces AnalysisPlan
-> Kusama validates permissions and cost
-> Inngest creates analysis run
-> Modal Sandbox downloads the selected dataset version
-> generated DuckDB SQL or Python executes
-> Redis streams logs
-> artifacts upload to Supabase Storage
-> final metadata is committed to Postgres
-> agent explains results inline
```

### Model Training

```text
UI or chat creates TrainingConfig
-> user confirms configuration
-> Inngest creates training run
-> Modal Function downloads normalized Parquet
-> AutoGluon trains candidate models
-> metrics and plots are generated
-> Redis streams progress and logs
-> artifacts upload to Supabase Storage
-> experiment records are committed to Postgres
-> best candidate becomes available for registration
```

### Deployment

```text
Register model version
-> validate artifact and schemas
-> promote version to deployment
-> inference service loads and caches artifact
-> POST /predict validates request
-> return prediction, probability, version, and latency
```

## 9. Core Data Model

- `workspaces`
- `workspace_members`
- `projects`
- `data_sources`
- `datasets`
- `dataset_versions`
- `dataset_columns`
- `analyses`
- `analysis_runs`
- `training_configs`
- `training_runs`
- `experiments`
- `experiment_metrics`
- `models`
- `model_versions`
- `deployments`
- `conversations`
- `messages`
- `audit_events`

Storage objects use immutable versioned paths:

```text
datasets/{workspace_id}/{dataset_id}/{version_id}/normalized.parquet
artifacts/{workspace_id}/{run_id}/confusion-matrix.png
models/{workspace_id}/{model_id}/{version_id}/model.joblib
```

## 10. Security and Reliability

- All storage buckets are private.
- Every exposed table has row-level security based on workspace membership.
- Supabase secret keys remain server-side.
- Generated code runs with bounded CPU, memory, disk, runtime, and network access.
- Sandboxes receive short-lived, scope-limited credentials or signed URLs.
- Agent tools enforce approval for training, transformations, deployments, and external writes.
- Workflow commands carry idempotency keys.
- Artifacts are immutable; new executions create new versions.
- Final workflow state is committed to Postgres even when live Redis data expires.
- Audit events record material agent and user actions.

## 11. Observability

- Sentry captures frontend, API, workflow, and inference errors.
- PostHog tracks activation and workflow completion funnels.
- Inngest provides durable workflow traces and retry visibility.
- Redis provides live logs; completed logs are archived to Storage.
- Each run records runtime, compute class, token usage, estimated cost, and failure category.

## 12. MVP Scope

### Included

1. Supabase authentication, workspaces, and projects
2. CSV and Parquet upload
3. Immutable normalized dataset versions
4. Palantir-style dataset preview, schema, health, and history
5. DuckDB SQL console
6. Agent-generated analysis with inline tables and charts
7. Binary classification through a visual training wizard
8. The same training workflow through chat and MCP
9. Live logs, experiment comparison, and model registration
10. Shared prediction endpoint

### Explicitly Deferred

- LangGraph
- Editable notebooks and long-lived IDE workspaces
- Monaco-based code editing
- Deep learning and fine-tuning
- Forecasting
- SHAP computation at scale
- Feature store
- Dedicated deployment infrastructure per model
- Arbitrary user-provided Docker images
- Broad connector catalog
- Real-time streaming dataset ingestion
- Enterprise governance and compliance features

## 13. Delivery Phases

### Phase 1: Data Foundation

- Authentication and workspaces
- Upload and private storage
- Ingestion workflow
- Dataset preview, schema, and health

### Phase 2: Agent Analysis

- Analysis plans and MCP commands
- Modal Sandbox execution
- Inline tables, charts, code, and provenance
- Saved analyses and transformed versions

### Phase 3: Model Studio

- Training configuration wizard
- Binary classification pipeline
- Live logs and experiment views
- Metrics, plots, and leaderboard

### Phase 4: Registry and Inference

- Model registry
- Deployment promotion
- Shared prediction endpoint
- Usage and error tracking

### Phase 5: Productization

- Invitations and notifications
- Stripe subscriptions or compute credits
- External connectors
- Regression and additional model types

## 14. Success Metrics

- Median time from upload to usable dataset preview
- Percentage of uploaded datasets successfully profiled
- Percentage of analysis runs that produce a usable artifact
- Percentage of users completing upload -> analysis -> training
- Median time from training request to registered model
- Training and analysis failure rates by category
- Prediction endpoint success rate and latency
- Weekly projects with at least one repeated analysis or experiment

## 15. MVP Acceptance Criteria

Kusama's MVP is complete when a new user can:

1. Sign up and create a project.
2. Upload a CSV dataset.
3. Inspect its rows, schema, health, and distributions.
4. Ask a question and receive a reproducible table or chart generated in an isolated sandbox.
5. Configure binary classification from the UI or chat.
6. Watch training progress and logs.
7. Compare candidate model metrics and artifacts.
8. Register the selected model.
9. Send a validated prediction request to a stable API endpoint.
10. Trace every result back to its dataset version, configuration, code, and run.
