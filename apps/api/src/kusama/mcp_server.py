from __future__ import annotations

import os
from uuid import uuid4

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    "Kusama",
    instructions=(
        "Project-scoped dataset analysis and model-lifecycle tools. "
        "The server intentionally exposes no shell, raw database, or storage access."
    ),
)


def _api_request(method: str, path: str, json: dict | None = None):
    token = os.environ.get("KUSAMA_MCP_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("KUSAMA_MCP_ACCESS_TOKEN is required")
    base_url = os.environ.get("KUSAMA_API_BASE_URL", "http://127.0.0.1:8000")
    try:
        response = httpx.request(
            method,
            f"{base_url.rstrip('/')}{path}",
            headers={"Authorization": f"Bearer {token}"},
            json=json,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise RuntimeError("Kusama API request failed") from error


def _submit(project_id: str, command: dict, idempotency_key: str | None) -> dict:
    return _api_request(
        "POST",
        "/runs",
        {
            "project_id": project_id,
            "idempotency_key": idempotency_key or str(uuid4()),
            "command": command,
        },
    )


@mcp.tool()
def list_datasets() -> list[dict]:
    """List datasets in the authenticated user's active project."""
    catalog = _api_request("GET", "/project-context")
    return catalog["datasets"]


@mcp.tool()
def inspect_dataset(dataset_version_id: str) -> dict:
    """Inspect one authorized immutable dataset version and its profile."""
    dataset = _api_request("GET", f"/datasets/{dataset_version_id}")
    return {
        key: dataset[key]
        for key in (
            "id",
            "status",
            "row_count",
            "column_count",
            "completeness",
            "duplicate_percentage",
            "health_status",
            "dataset_columns",
            "preview",
        )
    }


@mcp.tool()
def submit_sql_analysis(
    project_id: str,
    dataset_version_id: str,
    name: str,
    sql: str,
    idempotency_key: str | None = None,
) -> dict:
    """Submit bounded read-only SQL through Kusama's durable run ledger."""
    return _submit(
        project_id,
        {
            "kind": "analysis.sql",
            "dataset_version_id": dataset_version_id,
            "name": name,
            "sql": sql,
        },
        idempotency_key,
    )


@mcp.tool()
def start_training(
    project_id: str,
    dataset_version_id: str,
    name: str,
    target: str,
    task: str = "auto",
    primary_metric: str = "accuracy",
    approved: bool = False,
    idempotency_key: str | None = None,
) -> dict:
    """Submit a typed training command; compute remains approval-gated by default."""
    return _submit(
        project_id,
        {
            "kind": "training.start",
            "dataset_version_id": dataset_version_id,
            "name": name,
            "approved": approved,
            "config": {
                "target": target,
                "task": task,
                "primary_metric": primary_metric,
            },
        },
        idempotency_key,
    )


@mcp.tool()
def register_model(
    project_id: str,
    experiment_id: str,
    candidate_id: str,
    name: str,
    approved: bool = False,
    idempotency_key: str | None = None,
) -> dict:
    """Register one immutable experiment candidate as a model version."""
    return _submit(
        project_id,
        {
            "kind": "model.register",
            "experiment_id": experiment_id,
            "candidate_id": candidate_id,
            "name": name,
            "approved": approved,
        },
        idempotency_key,
    )


@mcp.tool()
def promote_model(
    project_id: str,
    model_version_id: str,
    deployment_name: str = "production",
    approved: bool = False,
    idempotency_key: str | None = None,
) -> dict:
    """Promote a registered model through the auditable deployment command."""
    return _submit(
        project_id,
        {
            "kind": "deployment.promote",
            "model_version_id": model_version_id,
            "name": deployment_name,
            "approved": approved,
        },
        idempotency_key,
    )


@mcp.tool()
def get_run_status(run_id: str) -> dict:
    """Read durable status, runtime, costs, and sanitized failure details."""
    run = _api_request("GET", f"/runs/{run_id}")
    return {
        key: run.get(key)
        for key in (
            "id",
            "command_type",
            "status",
            "started_at",
            "completed_at",
            "runtime_ms",
            "input_cost_usd",
            "output_cost_usd",
            "failure_category",
            "error_message",
        )
    }


@mcp.tool()
def compare_experiments(project_id: str, experiment_ids: list[str]) -> dict:
    """Compare immutable experiment configurations and candidate metrics."""
    if not 2 <= len(experiment_ids) <= 10:
        raise ValueError("Compare between 2 and 10 experiments")
    studio = _api_request("GET", f"/projects/{project_id}/studio")
    selected = set(experiment_ids)
    return {
        "experiments": [
            experiment
            for experiment in studio["experiments"]
            if experiment["id"] in selected
        ],
        "candidates": [
            candidate
            for candidate in studio["candidates"]
            if candidate["experiment_id"] in selected
        ],
    }


if __name__ == "__main__":
    mcp.run()
