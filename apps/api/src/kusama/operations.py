from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import posthog
import resend
import sentry_sdk
import stripe
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from postgrest.exceptions import APIError

from kusama.auth import authenticated_user_id
from kusama.connectors import create_connect_link, read_connection_status
from kusama.store import get_active_project, get_client, get_product_studio

router = APIRouter()


def initialize_observability() -> None:
    if dsn := os.environ.get("SENTRY_DSN"):
        sentry_sdk.init(dsn=dsn, traces_sample_rate=0.1, send_default_pii=False)
    if key := os.environ.get("POSTHOG_API_KEY"):
        posthog.project_api_key = key
        posthog.host = os.environ.get("POSTHOG_HOST", "https://us.i.posthog.com")
    resend.api_key = os.environ.get("RESEND_API_KEY", "")
    stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "")


def deliver_pending_notifications(limit: int = 100) -> int:
    if not resend.api_key:
        return 0
    response = (
        get_client()
        .table("notification_outbox")
        .select("id,user_id,template,payload")
        .is_("sent_at", "null")
        .order("created_at")
        .limit(limit)
        .execute()
    )
    delivered = 0
    for notification in response.data or []:
        if not notification["user_id"]:
            continue
        user = get_client().auth.admin.get_user_by_id(notification["user_id"])
        if not user or not user.user or not user.user.email:
            continue
        payload = notification["payload"]
        resend.Emails.send(
            {
                "from": os.environ.get(
                    "KUSAMA_EMAIL_FROM", "Kusama <onboarding@resend.dev>"
                ),
                "to": [user.user.email],
                "subject": f"Kusama run {notification['template'].removeprefix('run_')}",
                "html": f"<p>Your {payload['command_type']} run is now {notification['template'].removeprefix('run_')}.</p>",
            }
        )
        get_client().table("notification_outbox").update(
            {"sent_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", notification["id"]).is_("sent_at", "null").execute()
        delivered += 1
    return delivered


class InvitationRequest(BaseModel):
    email: str = Field(
        min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    role: str = Field(pattern="^(editor|viewer)$")


class ConnectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: str = Field(pattern="^postgres$")
    dsn: str = Field(min_length=10, max_length=4000)


class ComposioConnectionRequest(BaseModel):
    toolkit: str = Field(pattern="^(gmail|googledrive)$")


class ApiKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    rate_limit_per_minute: int = Field(default=60, ge=1, le=10_000)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class BudgetRequest(BaseModel):
    monthly_limit_usd: float = Field(ge=0, le=1_000_000)
    hard_limit: bool = True


@router.get("/workspaces/{workspace_id}/operations")
def read_workspace_operations(
    workspace_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    context = get_active_project(user_id)
    if context.workspace_id != workspace_id or context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    budget = (
        get_client()
        .table("workspace_budgets")
        .select("*")
        .eq("workspace_id", workspace_id)
        .maybe_single()
        .execute()
    )
    usage = (
        get_client()
        .table("usage_ledger")
        .select("category,cost_usd,occurred_at")
        .eq("workspace_id", workspace_id)
        .gte(
            "occurred_at",
            datetime.now(timezone.utc)
            .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            .isoformat(),
        )
        .execute()
    )
    invitations = (
        get_client()
        .table("workspace_invitations")
        .select("id,email,role,expires_at,accepted_at,created_at")
        .eq("workspace_id", workspace_id)
        .order("created_at", desc=True)
        .limit(100)
        .execute()
    )
    connections = (
        get_client()
        .table("connections")
        .select("id,name,provider,toolkit,status,created_at")
        .eq("project_id", context.project_id)
        .order("created_at", desc=True)
        .execute()
    )
    return {
        "budget": budget.data,
        "usage": usage.data or [],
        "invitations": invitations.data or [],
        "connections": connections.data or [],
    }


def _active_project(user_id: str, project_id: str, owner: bool = False):
    context = get_active_project(user_id)
    if context.project_id != project_id or context.role == "viewer":
        raise HTTPException(403, "Project write access is required")
    if owner and context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    return context


@router.post("/workspaces/{workspace_id}/invitations", status_code=201)
def invite_workspace_member(
    workspace_id: str,
    request: InvitationRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    context = get_active_project(user_id)
    if context.workspace_id != workspace_id or context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=7)
    invitation = (
        get_client()
        .table("workspace_invitations")
        .insert(
            {
                "workspace_id": workspace_id,
                "email": str(request.email).lower(),
                "role": request.role,
                "token_hash": sha256(token.encode()).hexdigest(),
                "invited_by": user_id,
                "expires_at": expires_at.isoformat(),
            }
        )
        .execute()
    )
    if not invitation.data:
        raise HTTPException(503, "Invitation could not be created")
    url = f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/invitations/{token}"
    if resend.api_key:
        resend.Emails.send(
            {
                "from": os.environ.get(
                    "KUSAMA_EMAIL_FROM", "Kusama <onboarding@resend.dev>"
                ),
                "to": [str(request.email)],
                "subject": "You were invited to a Kusama workspace",
                "html": f'<p>Your invitation expires in 7 days.</p><p><a href="{url}">Accept invitation</a></p>',
            }
        )
    return {"id": invitation.data[0]["id"], "expires_at": expires_at.isoformat()}


@router.post("/invitations/{token}/accept")
def accept_workspace_invitation(
    token: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    user = get_client().auth.admin.get_user_by_id(user_id)
    if not user or not user.user or user.user.email is None:
        raise HTTPException(404, "Invitation is invalid or expired")
    try:
        response = (
            get_client()
            .rpc(
                "accept_workspace_invitation",
                {
                    "p_user_id": user_id,
                    "p_token_hash": sha256(token.encode()).hexdigest(),
                    "p_email": user.user.email,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "P0002":
            raise HTTPException(404, "Invitation is invalid or expired") from error
        raise
    if not response.data:
        raise HTTPException(404, "Invitation is invalid or expired")
    return response.data


@router.post("/projects/{project_id}/connections", status_code=201)
def create_connection(
    project_id: str,
    request: ConnectionRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    _active_project(user_id, project_id)
    key = os.environ.get("KUSAMA_CREDENTIAL_KEY")
    if not key:
        raise HTTPException(503, "Connector encryption is not configured")
    encrypted = Fernet(key.encode()).encrypt(request.dsn.encode()).decode()
    response = (
        get_client()
        .table("connections")
        .insert(
            {
                "project_id": project_id,
                "provider": request.provider,
                "name": request.name,
                "encrypted_credentials": encrypted,
                "created_by": user_id,
            }
        )
        .execute()
    )
    if not response.data:
        raise HTTPException(503, "Connection could not be created")
    return {
        key: value
        for key, value in response.data[0].items()
        if key != "encrypted_credentials"
    }


@router.post("/projects/{project_id}/connections/composio", status_code=201)
def connect_composio_account(
    project_id: str,
    request: ComposioConnectionRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    _active_project(user_id, project_id)
    callback = (
        f"{os.environ.get('WEB_URL', 'http://localhost:3000')}"
        "/settings?connection=complete"
    )
    try:
        link = create_connect_link(user_id, request.toolkit, callback)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        raise HTTPException(503, "Connector authorization is unavailable") from error
    response = (
        get_client()
        .table("connections")
        .insert(
            {
                "project_id": project_id,
                "provider": "composio",
                "name": request.toolkit.replace("google", "Google ").title(),
                "external_account_id": link["connected_account_id"],
                "toolkit": request.toolkit,
                "status": "pending",
                "created_by": user_id,
            }
        )
        .execute()
    )
    if not response.data:
        raise HTTPException(503, "Connection could not be created")
    return {**response.data[0], "redirect_url": link["redirect_url"]}


@router.post("/connections/{connection_id}/refresh")
def refresh_composio_connection(
    connection_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    connection = (
        get_client()
        .table("connections")
        .select("id,project_id,provider,external_account_id")
        .eq("id", connection_id)
        .single()
        .execute()
    )
    if not connection.data or connection.data["provider"] != "composio":
        raise HTTPException(404, "Connection not found")
    _active_project(user_id, connection.data["project_id"])
    try:
        status_value = read_connection_status(connection.data["external_account_id"])
    except Exception as error:
        raise HTTPException(503, "Connection status is unavailable") from error
    updated = (
        get_client()
        .table("connections")
        .update({"status": status_value})
        .eq("id", connection_id)
        .execute()
    )
    return updated.data[0]


@router.post("/deployments/{deployment_id}/keys", status_code=201)
def create_prediction_key(
    deployment_id: str,
    request: ApiKeyRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    deployment = (
        get_client()
        .table("deployments")
        .select("id,project_id")
        .eq("id", deployment_id)
        .single()
        .execute()
    )
    if not deployment.data:
        raise HTTPException(404, "Deployment not found")
    _active_project(user_id, deployment.data["project_id"])
    raw_key = f"ksm_live_{secrets.token_urlsafe(32)}"
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=request.expires_in_days)
        if request.expires_in_days
        else None
    )
    response = (
        get_client()
        .table("prediction_api_keys")
        .insert(
            {
                "project_id": deployment.data["project_id"],
                "deployment_id": deployment_id,
                "name": request.name,
                "key_prefix": raw_key[:16],
                "key_hash": sha256(raw_key.encode()).hexdigest(),
                "rate_limit_per_minute": request.rate_limit_per_minute,
                "expires_at": expires_at.isoformat() if expires_at else None,
                "created_by": user_id,
            }
        )
        .execute()
    )
    if not response.data:
        raise HTTPException(503, "Prediction key could not be created")
    return {
        "id": response.data[0]["id"],
        "key": raw_key,
        "expires_at": response.data[0]["expires_at"],
    }


@router.delete("/deployments/{deployment_id}/keys/{key_id}", status_code=204)
def revoke_prediction_key(
    deployment_id: str,
    key_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> None:
    deployment = (
        get_client()
        .table("deployments")
        .select("id,project_id")
        .eq("id", deployment_id)
        .single()
        .execute()
    )
    if not deployment.data:
        raise HTTPException(404, "Deployment not found")
    _active_project(user_id, deployment.data["project_id"])
    response = (
        get_client()
        .table("prediction_api_keys")
        .update({"revoked_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", key_id)
        .eq("deployment_id", deployment_id)
        .is_("revoked_at", "null")
        .execute()
    )
    if not response.data:
        raise HTTPException(404, "Prediction key not found")


@router.get("/deployments/{deployment_id}/metrics")
def deployment_metrics(
    deployment_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    deployment = (
        get_client()
        .table("deployments")
        .select("id,project_id")
        .eq("id", deployment_id)
        .single()
        .execute()
    )
    if not deployment.data:
        raise HTTPException(404, "Deployment not found")
    get_product_studio(user_id, deployment.data["project_id"])
    events = (
        get_client()
        .table("prediction_events")
        .select("status,latency_ms,schema_valid,aggregate,occurred_at")
        .eq("deployment_id", deployment_id)
        .order("occurred_at", desc=True)
        .limit(1000)
        .execute()
    )
    rows = events.data or []
    latencies = [row["latency_ms"] for row in rows if row["latency_ms"] is not None]
    midpoint = min(100, max(1, (len(rows) + 1) // 2))

    def distribution(window: list[dict]) -> dict[str, float]:
        counts: dict[str, int] = {}
        for row in window:
            for label, count in (
                row.get("aggregate", {}).get("prediction_distribution", {}).items()
            ):
                counts[label] = counts.get(label, 0) + int(count)
        total = sum(counts.values())
        return (
            {label: count / total for label, count in counts.items()} if total else {}
        )

    recent_distribution = distribution(rows[:midpoint])
    baseline_distribution = distribution(rows[midpoint : midpoint * 2])
    labels = recent_distribution.keys() | baseline_distribution.keys()
    drift_score = (
        round(
            sum(
                abs(
                    recent_distribution.get(label, 0)
                    - baseline_distribution.get(label, 0)
                )
                for label in labels
            )
            / 2,
            4,
        )
        if recent_distribution and baseline_distribution
        else None
    )
    return {
        "request_count": len(rows),
        "error_count": sum(row["status"] == "failed" for row in rows),
        "schema_failure_count": sum(not row["schema_valid"] for row in rows),
        "average_latency_ms": round(sum(latencies) / len(latencies), 2)
        if latencies
        else None,
        "prediction_distribution": recent_distribution,
        "drift_score": drift_score,
        "events": rows,
        "quality_note": "Operational drift signals do not replace labeled quality evaluation.",
    }


@router.patch("/workspaces/{workspace_id}/budget")
def update_workspace_budget(
    workspace_id: str,
    request: BudgetRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    context = get_active_project(user_id)
    if context.workspace_id != workspace_id or context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    response = (
        get_client()
        .table("workspace_budgets")
        .upsert(
            {
                "workspace_id": workspace_id,
                "monthly_limit_usd": request.monthly_limit_usd,
                "hard_limit": request.hard_limit,
            }
        )
        .execute()
    )
    return response.data[0]


@router.post("/billing/checkout")
def create_billing_checkout(
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    context = get_active_project(user_id)
    if context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    price = os.environ.get("STRIPE_PRICE_ID")
    if not stripe.api_key or not price:
        raise HTTPException(503, "Billing is not configured")
    session = stripe.checkout.Session.create(
        mode="subscription",
        line_items=[{"price": price, "quantity": 1}],
        success_url=f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/studio?billing=success",
        cancel_url=f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/studio?billing=cancelled",
        client_reference_id=user_id,
        metadata={"user_id": user_id, "workspace_id": context.workspace_id},
        subscription_data={
            "metadata": {"user_id": user_id, "workspace_id": context.workspace_id}
        },
    )
    return {"url": session.url}


@router.post("/billing/webhooks/stripe", include_in_schema=False)
async def stripe_webhook(
    request: Request,
    stripe_signature: str = Header(alias="stripe-signature"),
) -> dict:
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(503, "Billing webhook is not configured")
    try:
        event = stripe.Webhook.construct_event(
            await request.body(), stripe_signature, secret
        )
    except (ValueError, stripe.SignatureVerificationError) as error:
        raise HTTPException(400, "Invalid Stripe webhook") from error
    if event["type"] in {
        "checkout.session.completed",
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "customer.subscription.paused",
        "customer.subscription.resumed",
    }:
        data = event["data"]["object"]
        metadata = data.get("metadata") or {}
        user_id = metadata.get("user_id") or data.get("client_reference_id")
        workspace_id = metadata.get("workspace_id")
        subscription_event = event["type"].startswith("customer.subscription.")
        subscription_status = (
            data.get("status", "inactive") if subscription_event else "active"
        )
        subscription_id = (
            data.get("id") if subscription_event else data.get("subscription")
        )
        if subscription_event and user_id:
            get_client().table("account_entitlements").upsert(
                {
                    "user_id": user_id,
                    "plan": (
                        "pro"
                        if subscription_status in {"active", "trialing"}
                        else "free"
                    ),
                    "subscription_status": subscription_status,
                    "stripe_customer_id": data.get("customer"),
                    "stripe_subscription_id": subscription_id,
                }
            ).execute()
        if workspace_id:
            get_client().table("workspace_budgets").upsert(
                {
                    "workspace_id": workspace_id,
                    "stripe_customer_id": data.get("customer"),
                }
            ).execute()
    return {"received": True}
