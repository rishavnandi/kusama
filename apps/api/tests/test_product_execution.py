from types import SimpleNamespace

import pytest

from kusama import product_execution


@pytest.mark.anyio
async def test_connector_action_executes_without_modal(monkeypatch):
    executed = []
    monkeypatch.setattr(
        product_execution,
        "execute_connector_action",
        lambda run: executed.append(run) or {"artifacts": [], "outputs": []},
    )
    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: pytest.fail("connector action used Modal"),
    )
    run = {
        "id": "run-1",
        "actor_id": "user-1",
        "project_id": "project-1",
        "command_type": "connector.action",
        "command_payload": {"action": "email_analysis"},
    }

    result = await product_execution.execute_remote_product(run)

    assert executed == [run]
    assert result["provenance"]["environment"]["executor"] == "inngest"


@pytest.mark.anyio
async def test_remote_product_uses_normalized_compute_and_records_call(monkeypatch):
    options = {}
    recorded = []

    class Call:
        object_id = "fc-123"
        get = SimpleNamespace(aio=lambda: _result())

    async def _result():
        return {"artifacts": [], "cost_usd": 0, "runtime_ms": 12_500}

    class Function:
        def with_options(self, **values):
            options.update(values)
            return self

        spawn = SimpleNamespace(aio=lambda _run: _spawn())

    async def _spawn():
        return Call()

    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: Function(),
    )
    monkeypatch.setattr(
        product_execution,
        "mark_run_external_execution",
        lambda *values: recorded.append(values),
    )
    monkeypatch.setattr(
        product_execution,
        "record_run_compute_usage",
        lambda run_id, runtime_ms: {
            "cost_usd": 0.031,
            "run_id": run_id,
            "runtime_ms": runtime_ms,
        },
    )
    result = await product_execution.execute_remote_product(
        {
            "id": "run-1",
            "project_id": "project-1",
            "command_type": "training.start",
            "command_payload": {},
            "compute_profile": {
                "cpu": 4,
                "memory_mb": 8192,
                "gpu": "L4",
                "gpu_count": 2,
                "timeout_seconds": 300,
            },
        }
    )

    assert options == {
        "cpu": 4.0,
        "memory": 8192,
        "gpu": "L4:2",
        "timeout": 300,
    }
    assert recorded == [("run-1", "fc-123", "function_call")]
    assert result["cost_usd"] == 0.031
    assert result["provenance"]["environment"]["executor"] == "modal"


def test_cancel_remote_execution_terminates_function_container(monkeypatch):
    cancelled = []
    call = SimpleNamespace(cancel=lambda **options: cancelled.append(options))
    monkeypatch.setattr(
        product_execution.modal.FunctionCall,
        "from_id",
        lambda execution_id: call if execution_id == "fc-123" else None,
    )

    product_execution.cancel_remote_execution(
        {
            "external_execution_id": "fc-123",
            "external_execution_kind": "function_call",
        }
    )

    assert cancelled == [{"terminate_containers": True}]


@pytest.mark.anyio
async def test_remote_product_cancels_call_when_registration_loses_race(monkeypatch):
    cancelled = []

    class Call:
        object_id = "fc-race"

        def cancel(self, **options):
            cancelled.append(options)

    class Function:
        def with_options(self, **_values):
            return self

        spawn = SimpleNamespace(aio=lambda _run: _spawn())

    async def _spawn():
        return Call()

    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: Function(),
    )
    monkeypatch.setattr(
        product_execution,
        "mark_run_external_execution",
        lambda *_args: (_ for _ in ()).throw(ValueError("Run is cancelled")),
    )

    with pytest.raises(ValueError, match="cancelled"):
        await product_execution.execute_remote_product(
            {
                "id": "run-1",
                "project_id": "project-1",
                "command_type": "training.start",
                "command_payload": {},
                "compute_profile": {},
            }
        )

    assert cancelled == [{"terminate_containers": True}]
