from types import SimpleNamespace

import pytest

from kusama import product_execution


@pytest.mark.anyio
async def test_model_registration_builds_valid_json_schemas(monkeypatch):
    monkeypatch.setattr(
        product_execution,
        "_registration_experiment",
        lambda _run: {
            "task": "binary_classification",
            "target_column": "churned",
            "config": {
                "feature_columns": ["age", "segment"],
                "excluded_columns": ["segment"],
            },
            "dataset_versions": {
                "dataset_columns": [
                    {
                        "name": "age",
                        "data_type": "BIGINT",
                        "null_percentage": 0,
                    },
                    {
                        "name": "segment",
                        "data_type": "VARCHAR",
                        "null_percentage": 2,
                    },
                    {
                        "name": "churned",
                        "data_type": "BOOLEAN",
                        "null_percentage": 0,
                    },
                ]
            },
        },
    )
    run = {
        "id": "run-1",
        "actor_id": "user-1",
        "project_id": "project-1",
        "command_type": "model.register",
        "command_payload": {"experiment_id": "experiment-1"},
    }

    result = await product_execution.execute_remote_product(run)

    assert result["input_schema"]["properties"] == {
        "age": {"type": "integer"},
    }
    assert result["input_schema"]["required"] == ["age"]
    assert result["output_schema"]["properties"]["prediction"]["type"] == "boolean"
    assert product_execution._json_schema_type("INTERVAL") == "string"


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
async def test_remote_product_dispatch_returns_without_waiting(monkeypatch):
    prepared = []
    registered = []

    class Call:
        object_id = "fc-detached"

        def cancel(self, **_options):
            raise AssertionError("registered dispatch must not be cancelled")

    class Function:
        def with_options(self, **_options):
            return self

        spawn = SimpleNamespace(aio=lambda payload: _spawn(payload))

    async def _spawn(payload):
        assert payload["_remote_completion_token"]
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
    monkeypatch.setattr(product_execution, "claim_remote_dispatch", lambda *_args: True)
    monkeypatch.setattr(
        product_execution,
        "register_remote_execution",
        lambda *args: registered.append(args),
    )

    token = await product_execution.dispatch_remote_product(
        {
            "id": "run-1",
            "project_id": "project-1",
            "command_type": "training.start",
            "command_payload": {},
            "compute_profile": {"timeout_seconds": 300},
        }
    )

    assert prepared[0][0][0] == token
    assert prepared[0][1] == {"run_id": "run-1"}
    assert registered == [(token, "fc-detached")]


@pytest.mark.anyio
async def test_remote_product_retry_does_not_spawn_again(monkeypatch):
    monkeypatch.setattr(
        product_execution, "prepare_remote_execution", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(product_execution, "claim_remote_dispatch", lambda *_args: False)
    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: pytest.fail("retry spawned duplicate compute"),
    )

    token = await product_execution.dispatch_remote_product(
        {
            "id": "run-1",
            "project_id": "project-1",
            "command_type": "training.start",
            "command_payload": {},
            "compute_profile": {},
        }
    )

    assert token == product_execution._completion_token("training.start", "run-1")


def test_cancel_remote_execution_cancels_function_call(monkeypatch):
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

    assert cancelled == [{}]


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

        spawn = SimpleNamespace(aio=lambda payload: _spawn(payload))

    async def _spawn(_payload):
        return Call()

    monkeypatch.setattr(
        product_execution.modal.Function,
        "from_name",
        lambda *_args, **_kwargs: Function(),
    )
    monkeypatch.setattr(
        product_execution,
        "prepare_remote_execution",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(product_execution, "claim_remote_dispatch", lambda *_args: True)
    monkeypatch.setattr(
        product_execution,
        "register_remote_execution",
        lambda *_args: (_ for _ in ()).throw(ValueError("Run is cancelled")),
    )

    with pytest.raises(ValueError, match="cancelled"):
        await product_execution.dispatch_remote_product(
            {
                "id": "run-1",
                "project_id": "project-1",
                "command_type": "training.start",
                "command_payload": {},
                "compute_profile": {},
            }
        )

    assert cancelled == [{}]


def test_cancel_modal_execution_cancels_registered_call(monkeypatch):
    cancelled = []
    call = SimpleNamespace(cancel=lambda **options: cancelled.append(options))
    monkeypatch.setattr(
        product_execution.modal.FunctionCall,
        "from_id",
        lambda execution_id: call if execution_id == "fc-remote" else None,
    )

    product_execution.cancel_modal_execution(
        {"external_execution_id": "fc-remote", "child_execution_id": None}
    )

    assert cancelled == [{}]
