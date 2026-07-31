from __future__ import annotations

from kusama.connectors import composio_client, toolkit_version
from kusama.store import get_client, get_product_studio


def _best_model_email(studio: dict) -> tuple[str, str]:
    experiments = {item["id"]: item for item in studio.get("experiments", [])}
    best: tuple[float, dict, dict] | None = None
    for candidate in studio.get("candidates", []):
        experiment = experiments.get(candidate.get("experiment_id"))
        if not experiment or experiment.get("status") not in {None, "succeeded"}:
            continue
        metric_name = experiment.get("primary_metric") or "primary_score"
        metrics = candidate.get("metrics") or {}
        raw_score = metrics.get(metric_name)
        if raw_score is None:
            # Training candidates persist the normalized score as
            # ``primary_score`` even when the experiment's metric is named
            # ``accuracy``, ``roc_auc``, or another task-specific metric.
            raw_score = metrics.get("primary_score")
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            continue
        lower_is_better = metric_name in {"rmse", "mae", "log_loss"}
        if best is None or (
            score < best[0] if lower_is_better else score > best[0]
        ):
            best = (score, candidate, experiment)
    if best is None:
        return (
            "No completed model metrics are available yet.",
            "Train and register a model in Kusama Studio, then try again.",
        )
    _, candidate, experiment = best
    metrics = candidate.get("metrics") or {}
    metric_name = experiment.get("primary_metric") or "primary_score"
    lines = [
        "Current best Kusama model metrics",
        "",
        f"Model: {experiment.get('name', 'Model')}",
        f"Task: {str(experiment.get('task', 'model')).replace('_', ' ')}",
        f"Target: {experiment.get('target_column', '—')}",
        f"Algorithm: {candidate.get('algorithm', '—')}",
        f"{metric_name}: {metrics.get(metric_name, metrics.get('primary_score', '—'))}",
        "",
        *[
            f"{key}: {value}"
            for key, value in metrics.items()
            if key not in {"primary_score", metric_name}
        ],
    ]
    return "\n".join(lines), "Best model metrics email sent."


def execute_connector_action(run: dict) -> dict:
    payload = run["command_payload"]
    if payload.get("action") not in {"email_analysis", "email_model_metrics"}:
        raise ValueError("Unsupported connector action")

    response = (
        get_client()
        .table("connections")
        .select("external_account_id,status,created_by")
        .eq("id", payload["connection_id"])
        .eq("project_id", run["project_id"])
        .eq("provider", "composio")
        .eq("created_by", run["actor_id"])
        .single()
        .execute()
    )
    if not response or not response.data or response.data["status"] != "active":
        raise ValueError("Composio connection is not active")

    subject = payload.get("subject")
    body = payload.get("body")
    output_message = "Analysis email sent."
    if payload.get("action") == "email_model_metrics":
        body, output_message = _best_model_email(
            get_product_studio(run["actor_id"], run["project_id"])
        )
        subject = "Kusama best model metrics"
    if not subject or not body:
        raise ValueError("Email content is unavailable")

    result = composio_client().tools.execute(
        "GMAIL_SEND_EMAIL",
        version=toolkit_version("gmail"),
        user_id=run["actor_id"],
        connected_account_id=response.data["external_account_id"],
        arguments={
            "recipient_email": payload["recipient_email"],
            "subject": subject,
            "body": body,
            "is_html": False,
        },
    )
    if not result.get("successful"):
        raise RuntimeError("Email delivery failed")
    return {
        "artifacts": [],
        "outputs": [
            {
                "position": 0,
                "output_type": "markdown",
                "payload": {"content": output_message},
            }
        ],
        "cost_usd": 0,
    }
