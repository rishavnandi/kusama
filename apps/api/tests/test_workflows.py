from types import SimpleNamespace

import pytest

from kusama import workflows


@pytest.mark.anyio
async def test_process_failure_marks_dataset_failed(monkeypatch):
    failed = []
    monkeypatch.setattr(
        workflows,
        "mark_dataset_failed",
        lambda version_id, message: failed.append((version_id, message)),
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

    assert failed == [("version-1", workflows.DATASET_FAILURE_MESSAGE)]


@pytest.mark.anyio
async def test_process_failure_propagates_finalization_errors(monkeypatch):
    def fail(*_args):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(workflows, "mark_dataset_failed", fail)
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
