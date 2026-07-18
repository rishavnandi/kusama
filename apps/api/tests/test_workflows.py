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
                "columns": [],
            },
            "sample": {"preview": [{"id": 1}]},
        }[stage]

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
                "columns": [],
            },
            [{"id": 1}],
        )
    ]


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
                "columns": [],
            },
            "sample": {"preview": []},
        }[stage]

    finalized = []

    def record(_version_id, step, _percentage, **_details):
        if step == "finalizing":
            raise ValueError("Dataset ingestion is not active")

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
    assert config.cancel[0].if_exp == (
        "event.data.version_id == async.data.version_id"
    )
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

    assert failed == [
        ("version-1", workflows.DATASET_FAILURE_MESSAGE, "internal")
    ]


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
