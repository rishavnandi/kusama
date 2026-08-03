from __future__ import annotations

import json
import asyncio
import os
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

import modal

from kusama.connector_execution import execute_connector_action
from kusama.store import (
    claim_remote_dispatch,
    get_client,
    prepare_remote_execution,
    register_remote_execution,
)

MODAL_ENVIRONMENT = os.environ.get("MODAL_ENVIRONMENT")
PRODUCT_APP_NAME = os.environ.get("KUSAMA_PRODUCT_MODAL_APP_NAME", "kusama-product")
MAX_MODAL_TIMEOUT_SECONDS = 3600
ISOLATED_CHILD_COMMANDS = frozenset({"training.start", "prediction.batch"})
ISOLATED_CHILD_ORCHESTRATION_OVERHEAD_SECONDS = 120


def _json_schema_type(data_type: str) -> str:
    normalized = data_type.upper().partition("(")[0].strip()
    if normalized in {
        "TINYINT",
        "SMALLINT",
        "INTEGER",
        "BIGINT",
        "HUGEINT",
        "UTINYINT",
        "USMALLINT",
        "UINTEGER",
        "UBIGINT",
        "UHUGEINT",
    }:
        return "integer"
    if normalized in {"DECIMAL", "DOUBLE", "FLOAT", "REAL", "NUMERIC"}:
        return "number"
    if normalized in {"BOOL", "BOOLEAN"}:
        return "boolean"
    return "string"


def _completion_token(execution_kind: str, resource_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"kusama:{execution_kind}:{resource_id}"))


def _remote_function_name(run: dict) -> str | None:
    command_type = run["command_type"]
    function_name = {
        "analysis.python": "run_python_analysis",
        "training.start": "train_model",
        "prediction.batch": "run_batch_prediction",
    }.get(command_type)
    if command_type == "connector.import":
        connection = (
            get_client()
            .table("connections")
            .select("provider")
            .eq("id", run["command_payload"]["connection_id"])
            .eq("project_id", run["project_id"])
            .eq("created_by", run["actor_id"])
            .single()
            .execute()
        )
        if not connection.data:
            raise ValueError("Connection is not available")
        function_name = (
            "run_composio_command"
            if connection.data["provider"] == "composio"
            else "import_postgres_resource"
        )
    return function_name


def _modal_timeout_budget(run: dict) -> int:
    requested_timeout = int(
        (run.get("compute_profile") or {}).get("timeout_seconds", 120)
    )
    if run["command_type"] not in ISOLATED_CHILD_COMMANDS:
        return requested_timeout
    return min(
        MAX_MODAL_TIMEOUT_SECONDS,
        requested_timeout + ISOLATED_CHILD_ORCHESTRATION_OVERHEAD_SECONDS,
    )


def _modal_run_payload(run: dict, completion_token: str, timeout: int) -> dict:
    payload = {**run, "_remote_completion_token": completion_token}
    if run["command_type"] in ISOLATED_CHILD_COMMANDS:
        payload["compute_profile"] = {
            **(run.get("compute_profile") or {}),
            "timeout_seconds": timeout,
        }
    return payload


async def dispatch_remote_product(run: dict) -> str:
    function_name = await asyncio.to_thread(_remote_function_name, run)
    if not function_name:
        raise ValueError("Command does not require remote compute")
    compute = run.get("compute_profile") or {}
    timeout = _modal_timeout_budget(run)
    completion_token = _completion_token(run["command_type"], run["id"])
    await asyncio.to_thread(
        prepare_remote_execution,
        completion_token,
        run["command_type"],
        timeout,
        run_id=run["id"],
    )
    if not await asyncio.to_thread(claim_remote_dispatch, completion_token):
        return completion_token
    function = modal.Function.from_name(
        PRODUCT_APP_NAME,
        function_name,
        environment_name=MODAL_ENVIRONMENT,
    )
    if run["command_type"] in {
        "analysis.python",
        "training.start",
        "prediction.batch",
    }:
        function = function.with_options(timeout=timeout)
    else:
        gpu = compute.get("gpu", "none")
        gpu_count = int(compute.get("gpu_count", 1))
        function = function.with_options(
            cpu=float(compute.get("cpu", 1)),
            memory=int(compute.get("memory_mb", 2048)),
            gpu=(
                None
                if gpu == "none"
                else gpu if gpu_count == 1 else f"{gpu}:{gpu_count}"
            ),
            timeout=timeout,
        )
    call = await function.spawn.aio(
        _modal_run_payload(run, completion_token, timeout)
    )
    try:
        await asyncio.to_thread(
            register_remote_execution, completion_token, call.object_id
        )
    except BaseException:
        await asyncio.to_thread(call.cancel)
        raise
    return completion_token


def _provenance(run: dict, outputs: list[dict]) -> dict:
    command = {
        "type": run["command_type"],
        "payload": run["command_payload"],
    }
    return {
        "command": command,
        "command_sha256": sha256(
            json.dumps(command, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "environment": {
            "executor": "modal",
            "application": PRODUCT_APP_NAME,
        },
        "inputs": [
            value
            for key, value in run["command_payload"].items()
            if key.endswith("_id")
        ],
        "outputs": outputs,
        "run_id": run["id"],
    }


def _registration_experiment(run: dict) -> dict | None:
    response = (
        get_client()
        .table("experiments")
        .select(
            "task,target_column,config,"
            "dataset_versions(dataset_columns(name,data_type,null_percentage))"
        )
        .eq("id", run["command_payload"]["experiment_id"])
        .eq("project_id", run["project_id"])
        .single()
        .execute()
    )
    return response.data


async def execute_remote_product(run: dict) -> dict:
    command_type = run["command_type"]
    if command_type == "connector.action":
        timeout = int((run.get("compute_profile") or {}).get("timeout_seconds", 60))
        result = await asyncio.wait_for(
            asyncio.to_thread(execute_connector_action, run), timeout=timeout
        )
        result["provenance"] = _provenance(run, result.get("artifacts", []))
        result["provenance"]["environment"]["executor"] = "inngest"
        return result
    function_name = await asyncio.to_thread(_remote_function_name, run)
    if not function_name:
        result: dict = {"artifacts": [], "outputs": []}
        if command_type == "model.register":
            experiment = await asyncio.to_thread(
                _registration_experiment,
                run,
            )
            if not experiment:
                raise ValueError("Experiment is not available")
            columns = experiment["dataset_versions"]["dataset_columns"]
            target_column = next(
                (
                    column
                    for column in columns
                    if column["name"] == experiment["target_column"]
                ),
                None,
            )
            if target_column is None:
                raise ValueError("Experiment target column is not available")
            config = experiment.get("config") or {}
            feature_columns = config.get("feature_columns") or [
                column["name"]
                for column in columns
                if column["name"] != experiment["target_column"]
            ]
            excluded_columns = set(config.get("excluded_columns") or [])
            properties = {
                column["name"]: {
                    "type": (
                        [_json_schema_type(column["data_type"]), "null"]
                        if float(column.get("null_percentage") or 0) > 0
                        else _json_schema_type(column["data_type"])
                    )
                }
                for column in columns
                if column["name"] in feature_columns
                and column["name"] not in excluded_columns
                and column["name"] != experiment["target_column"]
            }
            if not properties:
                raise ValueError("Experiment features are not available")
            result["input_schema"] = {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
            result["output_schema"] = {
                "type": "object",
                "properties": {
                    "prediction": {
                        "type": (
                            "number"
                            if experiment["task"] == "regression"
                            else _json_schema_type(target_column["data_type"])
                        )
                    },
                    "probabilities": {
                        "type": ["object", "null"],
                        "additionalProperties": {"type": "number"},
                    },
                },
                "required": ["prediction"],
                "additionalProperties": False,
            }
        result["provenance"] = _provenance(run, [])
        result["cost_usd"] = 0
        return result
    raise ValueError("Remote compute must use dispatch_remote_product")


def cancel_remote_execution(run: dict) -> None:
    execution_id = run.get("external_execution_id")
    if not execution_id:
        return
    if run.get("external_execution_kind") == "function_call":
        modal.FunctionCall.from_id(execution_id).cancel()
    elif run.get("external_execution_kind") == "sandbox":
        modal.Sandbox.from_id(execution_id).terminate()


def cancel_modal_call(execution_id: str | None) -> None:
    if execution_id:
        modal.FunctionCall.from_id(execution_id).cancel()


def cancel_modal_execution(execution: dict) -> None:
    child_id = execution.get("child_execution_id")
    if child_id:
        modal.Sandbox.from_id(child_id).terminate()
    cancel_modal_call(execution.get("external_execution_id"))
