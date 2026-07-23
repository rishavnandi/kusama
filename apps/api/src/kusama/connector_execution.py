from __future__ import annotations

from kusama.connectors import composio_client, toolkit_version
from kusama.store import get_client


def execute_connector_action(run: dict) -> dict:
    payload = run["command_payload"]
    if payload.get("action") != "email_analysis":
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

    result = composio_client().tools.execute(
        "GMAIL_SEND_EMAIL",
        version=toolkit_version("gmail"),
        user_id=run["actor_id"],
        connected_account_id=response.data["external_account_id"],
        arguments={
            "recipient_email": payload["recipient_email"],
            "subject": payload["subject"],
            "body": payload["body"],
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
                "payload": {"content": "Analysis email sent."},
            }
        ],
        "cost_usd": 0,
    }
