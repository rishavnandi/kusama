from __future__ import annotations

import os
from functools import lru_cache
from uuid import uuid4

from mcp.server.fastmcp import FastMCP

from kusama.commands import RunSubmission, submit_command
from kusama.store import get_dataset, get_product_studio, get_project_catalog, get_run

mcp = FastMCP(
    "Kusama",
    instructions=(
        "Project-scoped dataset analysis and model-lifecycle tools. "
        "The server intentionally exposes no shell, raw database, or storage access."
    ),
)


@lru_cache(maxsize=1)
def _user_id() -> str:
    token = os.environ.get("KUSAMA_MCP_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("KUSAMA_MCP_ACCESS_TOKEN is required")
    from kusama.store import get_client

    response = get_client().auth.get_user(token)
    if not response or not response.user:
        raise RuntimeError("Kusama MCP authentication failed")
    return str(response.user.id)


def _submit(project_id: str, command: dict, idempotency_key: str | None) -> dict:
    submission = RunSubmission.model_validate(
        {
            "project_id": project_id,
            "idempotency_key": idempotency_key or str(uuid4()),
            "command": command,
        }
    )
    return submit_command(submission, _user_id())


@mcp.tool()
def list_datasets() -> list[dict]:
    """List datasets in the authenticated user's active project."""
    catalog = get_project_catalog(_user_id())
    return catalog["datasets"]


@mcp.tool()
def inspect_dataset(dataset_version_id: str) -> dict:
    """Inspect one authorized immutable dataset version and its profile."""
    dataset = get_dataset(dataset_version_id, _user_id())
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
    run = get_run(run_id, _user_id())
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
    studio = get_product_studio(_user_id(), project_id)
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
