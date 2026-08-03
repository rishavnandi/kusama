from types import SimpleNamespace

import pytest

from kusama import product_execution


def test_modal_timeout_budget_only_expands_isolated_parent():
    assert product_execution._modal_timeout_budget(
        {
            "command_type": "training.start",
            "compute_profile": {"timeout_seconds": 120},
        }
    ) == 240
    assert product_execution._modal_timeout_budget(
        {
            "command_type": "prediction.batch",
            "compute_profile": {"timeout_seconds": 120},
        }
    ) == 240
    assert product_execution._modal_timeout_budget(
        {
            "command_type": "analysis.python",
            "compute_profile": {"timeout_seconds": 120},
        }
    ) == 120
    assert product_execution._modal_timeout_budget(
        {
            "command_type": "training.start",
            "compute_profile": {"timeout_seconds": 3600},
        }
    ) == 3720
    assert product_execution._modal_timeout_budget(
        {
            "command_type": "training.start",
            "compute_profile": {"timeout_seconds": 7200},
        }
    ) == 3720


def test_modal_run_payload_preserves_requested_compute_profile():
    run = {
        "command_type": "training.start",
        "compute_profile": {"timeout_seconds": 120},
    }

    payload = product_execution._modal_run_payload(run, "completion-token")

    assert payload["compute_profile"] is run["compute_profile"]
    assert payload["compute_profile"]["timeout_seconds"] == 120
    assert payload["_remote_completion_token"] == "completion-token"
    assert "_remote_completion_token" not in run


@pytest.mark.anyio
async def test_training_dispatch_passes_overhead_only_to_modal(monkeypatch):
    prepared = []
    registered = []
    options = []
    spawned = []

    class Call:
        object_id = "fc-training"

        def cancel(self, **_options):
            raise AssertionError("registered dispatch must not be cancelled")

    class Function:
        def with_options(self, **values):
            options.append(values)
            return self

        spawn = SimpleNamespace(aio=lambda payload: _spawn(payload))

    async def _spawn(payload):
        spawned.append(payload)
        return Call()

    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: Function(),
    )
    monkeypatch.setattr(
        product_execution,
        "prepare_remote_execution",
        lambda *args, **kwargs: prepared.append((args, kwargs)),
    )
    monkeypatch.setattr(
        product_execution, "claim_remote_dispatch", lambda *_args: True
    )
    monkeypatch.setattr(
        product_execution,
        "register_remote_execution",
        lambda *args: registered.append(args),
    )

    run = {
        "id": "run-1",
        "project_id": "project-1",
        "command_type": "training.start",
        "command_payload": {
            "config": {"search": {"timeout_seconds": 120}}
        },
        "compute_profile": {
            "cpu": 1,
            "memory_mb": 2048,
            "gpu": "none",
            "timeout_seconds": 120,
        },
    }

    token = await product_execution.dispatch_remote_product(run)

    assert prepared[0][0] == (token, "training.start", 240)
    assert prepared[0][1] == {"run_id": "run-1"}
    assert options == [{"timeout": 240}]
    assert spawned[0]["compute_profile"] is run["compute_profile"]
    assert spawned[0]["compute_profile"]["timeout_seconds"] == 120
    assert spawned[0]["command_payload"] == run["command_payload"]
    assert spawned[0]["_remote_completion_token"] == token
    assert run["compute_profile"]["timeout_seconds"] == 120
    assert registered == [(token, "fc-training")]
