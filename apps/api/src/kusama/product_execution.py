from __future__ import annotations

import json
import os
from hashlib import sha256
from urllib.parse import urlparse

import modal

from kusama.store import get_client, get_normalized_signed_url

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
        timeout=300,
        cpu=(1.0, 2.0),
        memory=(1024, 2048),
        outbound_domain_allowlist=[host],
    )
    sandbox.wait()
    stdout = sandbox.stdout.read()
    stderr = sandbox.stderr.read()
    if sandbox.returncode != 0:
        raise RuntimeError(f"Python analysis failed: {stderr[-2000:]}")
    if len(stdout.encode()) > MAX_SANDBOX_OUTPUT_BYTES:
        raise ValueError("Python analysis output is too large")
    outputs = [
        {
            "position": 0,
            "output_type": "markdown",
            "payload": {"content": stdout or "Analysis completed without text output."},
        }
    ]
    return {
        "artifacts": [],
        "outputs": outputs,
        "provenance": _provenance(run, outputs),
        "cost_usd": 0,
    }


async def execute_remote_product(run: dict) -> dict:
    command_type = run["command_type"]
    function_name = {
        "training.start": "train_model",
        "prediction.batch": "run_batch_prediction",
        "connector.import": "import_postgres_resource",
    }.get(command_type)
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
    result = await function.remote.aio(run)
    result["provenance"] = _provenance(run, result.get("artifacts", []))
    return result
