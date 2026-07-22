from __future__ import annotations

import json
import asyncio
import os
from hashlib import sha256
from time import perf_counter
from urllib.parse import urlparse

import modal

from kusama.connector_execution import execute_connector_action
from kusama.store import (
    get_client,
    get_normalized_signed_url,
    mark_run_external_execution,
    record_run_compute_usage,
)

MAX_SANDBOX_OUTPUT_BYTES = 1024 * 1024
MODAL_ENVIRONMENT = os.environ.get("MODAL_ENVIRONMENT")
PRODUCT_APP_NAME = os.environ.get("KUSAMA_PRODUCT_MODAL_APP_NAME", "kusama-product")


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


def execute_python_analysis(run: dict, user_id: str) -> dict:
    payload = run["command_payload"]
    dataset_url = get_normalized_signed_url(
        payload["dataset_version_id"], user_id, expires_in=600
    )
    host = urlparse(dataset_url).hostname
    if not host:
        raise ValueError("Dataset URL is invalid")

    image = modal.Image.debian_slim(python_version="3.14").uv_pip_install(
        "duckdb==1.5.4",
        "pandas==3.0.3",
        "pyarrow==25.0.0",
        "plotly==6.9.0",
    )
    app = modal.App.lookup(PRODUCT_APP_NAME, create_if_missing=True)
    wrapper = """
import os
import urllib.request

dataset_path = "/tmp/dataset.parquet"
urllib.request.urlretrieve(os.environ["KUSAMA_DATASET_URL"], dataset_path)
os.environ["KUSAMA_DATASET_PATH"] = dataset_path
exec(compile(os.environ["KUSAMA_ANALYSIS_CODE"], "<kusama-analysis>", "exec"), {})
"""
    compute = run.get("compute_profile") or {}
    gpu = compute.get("gpu", "none")
    gpu_count = int(compute.get("gpu_count", 1))
    gpu_request = None if gpu == "none" else (
        gpu if gpu_count == 1 else f"{gpu}:{gpu_count}"
    )
    sandbox = modal.Sandbox.create(
        "python",
        "-c",
        wrapper,
        app=app,
        image=image,
        env={
            "KUSAMA_DATASET_URL": dataset_url,
            "KUSAMA_ANALYSIS_CODE": payload["code"],
        },
        timeout=int(compute.get("timeout_seconds", 120)),
        cpu=float(compute.get("cpu", 1)),
        memory=int(compute.get("memory_mb", 2048)),
        gpu=gpu_request,
        outbound_domain_allowlist=[host],
    )
    try:
        mark_run_external_execution(run["id"], sandbox.object_id, "sandbox")
    except BaseException:
        sandbox.terminate()
        raise
    try:
        started = perf_counter()
        sandbox.wait()
        stdout = sandbox.stdout.read()
        stderr = sandbox.stderr.read()
        if sandbox.returncode != 0:
            raise RuntimeError(f"Python analysis failed: {stderr[-2000:]}")
    finally:
        sandbox.terminate()
    if len(stdout.encode()) > MAX_SANDBOX_OUTPUT_BYTES:
        raise ValueError("Python analysis output is too large")
    outputs = [
        {
            "position": 0,
            "output_type": "markdown",
            "payload": {"content": stdout or "Analysis completed without text output."},
        }
    ]
    usage = record_run_compute_usage(
        run["id"], max(0, int((perf_counter() - started) * 1000))
    )
    return {
        "artifacts": [],
        "outputs": outputs,
        "provenance": _provenance(run, outputs),
        "cost_usd": usage["cost_usd"],
    }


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
    function_name = {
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
    if not function_name:
        result: dict = {"artifacts": [], "outputs": []}
        if command_type == "model.register":
            experiment = (
                get_client()
                .table("experiments")
                .select(
                    "task,target_column,dataset_versions(dataset_columns(name,data_type))"
                )
                .eq("id", run["command_payload"]["experiment_id"])
                .eq("project_id", run["project_id"])
                .single()
                .execute()
            )
            if not experiment.data:
                raise ValueError("Experiment is not available")
            columns = experiment.data["dataset_versions"]["dataset_columns"]
            result["input_schema"] = {
                "type": "object",
                "properties": {
                    column["name"]: {"type": column["data_type"]}
                    for column in columns
                    if column["name"] != experiment.data["target_column"]
                },
            }
            result["output_schema"] = {
                "task": experiment.data["task"],
                "prediction": "number"
                if experiment.data["task"] == "regression"
                else "string",
                "probabilities": experiment.data["task"] != "regression",
            }
        result["provenance"] = _provenance(run, [])
        result["cost_usd"] = 0
        return result
    function = modal.Function.from_name(
        PRODUCT_APP_NAME,
        function_name,
        environment_name=MODAL_ENVIRONMENT,
    )
    compute = run.get("compute_profile") or {}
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
        timeout=int(compute.get("timeout_seconds", 120)),
    )
    call = await function.spawn.aio(run)
    try:
        await asyncio.to_thread(
            mark_run_external_execution, run["id"], call.object_id, "function_call"
        )
    except BaseException:
        await asyncio.to_thread(call.cancel, terminate_containers=True)
        raise
    result = await call.get.aio()
    runtime_ms = result.get("runtime_ms")
    if not isinstance(runtime_ms, int) or runtime_ms < 0:
        raise ValueError("Remote compute did not report a valid runtime")
    usage = await asyncio.to_thread(record_run_compute_usage, run["id"], runtime_ms)
    result["cost_usd"] = usage["cost_usd"]
    result["provenance"] = _provenance(run, result.get("artifacts", []))
    return result


def cancel_remote_execution(run: dict) -> None:
    execution_id = run.get("external_execution_id")
    if not execution_id:
        return
    if run.get("external_execution_kind") == "function_call":
        modal.FunctionCall.from_id(execution_id).cancel(terminate_containers=True)
    elif run.get("external_execution_kind") == "sandbox":
        modal.Sandbox.from_id(execution_id).terminate()
