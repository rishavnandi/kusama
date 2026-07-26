import inspect
from types import SimpleNamespace

import pytest

from kusama import workflows


class RecordingStep:
    def __init__(self):
        self.names = []

    async def run(self, name, operation):
        self.names.append(name)
        result = operation()
        if inspect.isawaitable(result):
            return await result
        return result


@pytest.mark.anyio
async def test_modal_dataset_ingestion_checkpoints_after_dispatch(monkeypatch):
    dispatched = []
    monkeypatch.setattr(workflows, "INGESTION_BACKEND", "modal")

    async def dispatch(version_id, run_id):
        dispatched.append((version_id, run_id))
        return "token-1"

    monkeypatch.setattr(workflows, "_dispatch_dataset_ingestion", dispatch)
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"version_id": "version-1"}),
        step=RecordingStep(),
        run_id="inngest-1",
    )

    result = await workflows.process_dataset._handler(ctx)

    assert result == {"version_id": "version-1", "status": "processing"}
    assert dispatched == [("version-1", "inngest-1")]
    assert ctx.step.names == ["dispatch-modal-ingestion"]


@pytest.mark.anyio
async def test_remote_completion_consumes_persisted_result(monkeypatch):
    consumed = []
    monkeypatch.setattr(
        workflows,
        "consume_remote_execution",
        lambda token: consumed.append(token) or True,
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"completion_token": "token-1"}),
        step=RecordingStep(),
    )

    result = await workflows.complete_remote_execution._handler(ctx)

    assert result == {"completion_token": "token-1", "status": "completed"}
    assert consumed == ["token-1"]


@pytest.mark.anyio
async def test_process_dataset_runs_distinct_retryable_stages(monkeypatch):
    remote_calls = []
    progress = []
    finalized = []

    async def run_remote(stage, version_id):
        remote_calls.append((stage, version_id))
        return {
            "validate": {"source_checksum": "a" * 64},
            "normalize": {},
            "profile": {
                "row_count": 1,
                "column_count": 1,
                "size_bytes": 100,
                "completeness": 100.0,
                "duplicate_percentage": 0.0,
                "health_status": "healthy",
                "distribution_status": "complete",
                "columns": [
                    {
                        "name": "id",
                        "type": "BIGINT",
                        "null_percentage": 0,
                        "unique_count": 1,
                        "sample": 1,
                    }
                ],
            },
            "sample": {"preview": [{"id": 1}]},
        }[stage]

    monkeypatch.setattr(workflows, "INGESTION_BACKEND", "local")
    monkeypatch.setattr(workflows, "run_remote_ingestion_stage", run_remote)
    monkeypatch.setattr(
        workflows,
        "record_dataset_ingestion_step",
        lambda version_id, step, percentage, **details: progress.append(
            (version_id, step, percentage, details)
        ),
    )
    monkeypatch.setattr(
        workflows,
        "finalize_dataset_ingestion",
        lambda version_id, profile, preview: finalized.append(
            (version_id, profile, preview)
        ),
    )
    step = RecordingStep()
    ctx = SimpleNamespace(
        event=SimpleNamespace(
            data={
                "version_id": "version-1",
                "user_id": "user-1",
                "workspace_id": "workspace-1",
            }
        ),
        step=step,
        run_id="run-1",
    )

    result = await workflows.process_dataset._handler(ctx)

    assert result == {"version_id": "version-1", "status": "ready"}
    assert step.names == [
        "validate-source",
        "normalize-source",
        "profile-dataset",
        "sample-dataset",
        "finalize-dataset",
    ]
    assert remote_calls == [
        ("validate", "version-1"),
        ("normalize", "version-1"),
        ("profile", "version-1"),
        ("sample", "version-1"),
    ]
    assert progress[0] == (
        "version-1",
        "validating",
        10,
        {"run_id": "run-1"},
    )
    assert progress[1][-1] == {"source_checksum": "a" * 64}
    assert finalized == [
        (
            "version-1",
            {
                "row_count": 1,
                "column_count": 1,
                "size_bytes": 100,
                "completeness": 100.0,
                "duplicate_percentage": 0.0,
                "health_status": "healthy",
                "distribution_status": "complete",
                "columns": [
                    {
                        "name": "id",
                        "type": "BIGINT",
                        "null_percentage": 0,
                        "unique_count": 1,
                        "sample": 1,
                    }
                ],
            },
            [{"id": 1}],
        )
    ]


@pytest.mark.anyio
async def test_remote_transform_rejects_unknown_backend_before_modal(monkeypatch):
    monkeypatch.setattr(workflows, "INGESTION_BACKEND", "unknown")
    monkeypatch.setattr(
        workflows.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: pytest.fail("Modal must not be called"),
    )

    with pytest.raises(ValueError, match="Unsupported synchronous backend"):
        await workflows.run_remote_transform(
            {
                "source_version_id": "source",
                "output_version_id": "output",
                "sql": "SELECT 1",
            }
        )


@pytest.mark.anyio
async def test_finalization_replay_reaches_idempotent_rpc_when_already_ready(
    monkeypatch,
):
    async def run_remote(stage, _version_id):
        return {
            "validate": {"source_checksum": "a" * 64},
            "normalize": {},
            "profile": {
                "row_count": 0,
                "column_count": 0,
                "size_bytes": 0,
                "completeness": 100.0,
                "duplicate_percentage": 0.0,
                "health_status": "healthy",
                "distribution_status": "complete",
                "columns": [],
            },
            "sample": {"preview": []},
        }[stage]

    finalized = []

    def record(_version_id, step, _percentage, **_details):
        if step == "finalizing":
            raise ValueError("Dataset ingestion is not active")

    monkeypatch.setattr(workflows, "INGESTION_BACKEND", "local")
    monkeypatch.setattr(workflows, "run_remote_ingestion_stage", run_remote)
    monkeypatch.setattr(workflows, "record_dataset_ingestion_step", record)
    monkeypatch.setattr(
        workflows,
        "finalize_dataset_ingestion",
        lambda *args: finalized.append(args),
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"version_id": "version-1"}),
        step=RecordingStep(),
        run_id="run-1",
    )

    await workflows.process_dataset._handler(ctx)

    assert len(finalized) == 1


def test_process_dataset_has_tenant_concurrency_cancellation_and_timeout():
    config = workflows.process_dataset.get_config("http://localhost/api/inngest").main

    assert config.concurrency[0].limit == workflows.WORKSPACE_CONCURRENCY
    assert config.concurrency[0].key == "event.data.workspace_id"
    assert config.cancel[0].event == workflows.DATASET_CANCELLED_EVENT
    assert config.cancel[0].if_exp == ("event.data.version_id == async.data.version_id")
    assert config.timeouts.finish == workflows.PROCESS_TIMEOUT


@pytest.mark.anyio
async def test_process_failure_marks_dataset_failed(monkeypatch):
    failed = []
    monkeypatch.setattr(
        workflows,
        "mark_dataset_ingestion_failed",
        lambda version_id, message, code: failed.append((version_id, message, code)),
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(
            data={
                "error": {"message": "private provider failure"},
                "event": {"data": {"version_id": "version-1"}},
            }
        )
    )

    await workflows._finalize_dataset_failure(ctx)

    assert failed == [("version-1", workflows.DATASET_FAILURE_MESSAGE, "internal")]


@pytest.mark.anyio
async def test_process_failure_maps_known_integrity_error_to_safe_code(monkeypatch):
    failed = []
    monkeypatch.setattr(
        workflows,
        "mark_dataset_ingestion_failed",
        lambda version_id, message, code: failed.append((version_id, message, code)),
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(
            data={
                "error": {"message": "Dataset source changed after validation"},
                "event": {"data": {"version_id": "version-1"}},
            }
        )
    )

    await workflows._finalize_dataset_failure(ctx)

    assert failed == [
        (
            "version-1",
            workflows.FAILURE_MESSAGES["source_changed"],
            "source_changed",
        )
    ]


@pytest.mark.anyio
async def test_process_failure_propagates_finalization_errors(monkeypatch):
    def fail(*_args):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(workflows, "mark_dataset_ingestion_failed", fail)
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"event": {"data": {"version_id": "version-1"}}})
    )

    with pytest.raises(RuntimeError, match="database unavailable"):
        await workflows._finalize_dataset_failure(ctx)


def test_failure_finalizer_is_a_retryable_inngest_function():
    config = workflows.finalize_dataset_failure.get_config(
        "http://localhost/api/inngest"
    )

    assert config.on_failure is None
    assert config.main.steps["step"].retries.attempts == workflows.PROCESS_RETRIES
    assert config.main.triggers[0].event == "inngest/function.failed"
    assert workflows.process_dataset.id in config.main.triggers[0].expression


@pytest.mark.anyio
async def test_analysis_run_executes_through_durable_run_lifecycle(monkeypatch):
    events = []
    monkeypatch.setattr(
        workflows,
        "get_run_for_execution",
        lambda *_args: {
            "id": "run-1",
            "command_type": "analysis.sql",
            "command_payload": {
                "dataset_version_id": "version-1",
                "sql": "SELECT count(*) FROM dataset",
            },
        },
    )
    monkeypatch.setattr(
        workflows, "start_run", lambda run_id: events.append(("start", run_id))
    )
    monkeypatch.setattr(
        workflows,
        "execute_analysis_run",
        lambda run, user_id: events.append(("execute", run["id"], user_id)),
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"run_id": "run-1", "user_id": "user-1"}),
        step=RecordingStep(),
    )

    result = await workflows.process_run._handler(ctx)

    assert result == {"run_id": "run-1", "status": "succeeded"}
    assert events == [("start", "run-1"), ("execute", "run-1", "user-1")]


@pytest.mark.anyio
async def test_modal_product_run_checkpoints_after_dispatch(monkeypatch):
    events = []
    monkeypatch.setattr(
        workflows,
        "get_run_for_execution",
        lambda *_args: {
            "id": "run-1",
            "project_id": "project-1",
            "command_type": "training.start",
            "command_payload": {},
            "compute_profile": {"timeout_seconds": 120},
        },
    )
    monkeypatch.setattr(
        workflows, "start_run", lambda run_id: events.append(("start", run_id))
    )

    async def dispatch(run):
        events.append(("dispatch", run["id"]))
        return "token-1"

    monkeypatch.setattr(workflows, "dispatch_remote_product", dispatch)
    monkeypatch.setattr(
        workflows,
        "complete_product_run",
        lambda *_args: pytest.fail("detached work completed in the dispatch request"),
    )
    ctx = SimpleNamespace(
        event=SimpleNamespace(data={"run_id": "run-1", "user_id": "user-1"}),
        step=RecordingStep(),
    )

    result = await workflows.process_run._handler(ctx)

    assert result == {"run_id": "run-1", "status": "running"}
    assert events == [("start", "run-1"), ("dispatch", "run-1")]


@pytest.mark.anyio
async def test_reconciles_persisted_runs_that_missed_initial_dispatch(monkeypatch):
    calls = []
    monkeypatch.setattr(
        workflows,
        "list_pending_run_dispatches",
        lambda: [
            {
                "id": "run-1",
                "actor_id": "user-1",
                "project_id": "project-1",
            }
        ],
    )

    async def enqueue(run_id, user_id, project_id):
        calls.append(("enqueue", run_id, user_id, project_id))

    monkeypatch.setattr(workflows, "enqueue_run", enqueue)
    monkeypatch.setattr(
        workflows,
        "mark_run_dispatched",
        lambda run_id: calls.append(("mark", run_id)),
    )
    step = RecordingStep()

    result = await workflows.reconcile_run_dispatches._handler(
        SimpleNamespace(step=step)
    )

    assert result == {"dispatched": 1}
    assert calls == [
        ("enqueue", "run-1", "user-1", "project-1"),
        ("mark", "run-1"),
    ]


@pytest.mark.anyio
async def test_reconciles_uploaded_datasets_that_missed_initial_dispatch(monkeypatch):
    calls = []
    monkeypatch.setattr(
        workflows,
        "list_pending_dataset_dispatches",
        lambda: [{"id": "version-1", "created_by": "user-1"}],
    )

    async def enqueue(version_id, user_id):
        calls.append(("enqueue", version_id, user_id))

    monkeypatch.setattr(workflows, "enqueue_dataset", enqueue)
    monkeypatch.setattr(
        workflows,
        "mark_dataset_dispatched",
        lambda version_id: calls.append(("mark", version_id)),
    )

    result = await workflows.reconcile_dataset_dispatches._handler(
        SimpleNamespace(step=RecordingStep())
    )

    assert result == {"dispatched": 1}
    assert calls == [
        ("enqueue", "version-1", "user-1"),
        ("mark", "version-1"),
    ]
