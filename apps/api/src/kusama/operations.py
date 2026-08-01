from __future__ import annotations

import os
import re
import secrets
import logging
from functools import lru_cache
from html import escape
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import posthog
import resend
import sentry_sdk
import stripe
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from postgrest.exceptions import APIError
from uuid import uuid4

from kusama.auth import authenticated_user_id
from kusama.connectors import (
    composio_client,
    create_connect_link,
    read_connection_status,
    toolkit_version,
)
from kusama.store import get_active_project, get_client, get_product_studio

router = APIRouter()
logger = logging.getLogger("uvicorn.error")


def initialize_observability() -> None:
    if dsn := os.environ.get("SENTRY_DSN"):
        sentry_sdk.init(dsn=dsn, traces_sample_rate=0.1, send_default_pii=False)
    if key := os.environ.get("POSTHOG_API_KEY"):
        posthog.api_key = key
        posthog.host = os.environ.get("POSTHOG_HOST", "https://us.i.posthog.com")
        posthog.sync_mode = True
    resend.api_key = os.environ.get("RESEND_API_KEY", "")
    stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "")
    stripe.api_version = "2026-06-24.dahlia"
    stripe.max_network_retries = 2


@lru_cache(maxsize=1)
def _inference_base_url() -> str | None:
    configured = os.environ.get("KUSAMA_INFERENCE_BASE_URL", "").strip()
    if configured:
        return configured.rstrip("/")

    try:
        import modal

        function = modal.Function.from_name(
            os.environ.get("KUSAMA_PRODUCT_MODAL_APP_NAME", "kusama-product"),
            "inference_app",
            environment_name=os.environ.get("MODAL_ENVIRONMENT") or None,
        )
        url = function.get_web_url()
        return url.rstrip("/") if url else None
    except Exception:
        logger.debug("Inference web URL could not be resolved from Modal", exc_info=True)
        return None


def _account_entitlement(user_id: str) -> dict:
    response = (
        get_client().rpc("get_account_entitlement", {"p_user_id": user_id}).execute()
    )
    if not response or not response.data:
        raise HTTPException(503, "Billing status is unavailable")
    return response.data


def _stripe_object_id(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        identifier = value.get("id")
        return identifier if isinstance(identifier, str) else None
    return None


def _stripe_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    converter = getattr(value, "_to_dict_recursive", None)
    if callable(converter):
        converted = converter()
        if isinstance(converted, dict):
            return converted
    raise ValueError("Stripe object has an invalid shape")


def _stripe_period_end(data: dict) -> str | None:
    value = data.get("current_period_end")
    if not isinstance(value, (int, float)):
        items = data.get("items") or {}
        rows = items.get("data") or [] if isinstance(items, dict) else []
        value = rows[0].get("current_period_end") if rows else None
    if not isinstance(value, (int, float)):
        return None
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def _stripe_price_ids(data: dict) -> set[str]:
    items = data.get("items") or {}
    rows = items.get("data") or [] if isinstance(items, dict) else []
    return {
        price_id
        for row in rows
        if (price_id := _stripe_object_id(row.get("price"))) is not None
    }


def _stripe_expected_livemode() -> bool:
    configured = os.environ.get("STRIPE_LIVEMODE")
    if configured is not None:
        return configured.lower() in {"1", "true", "yes"}
    return str(stripe.api_key or "").startswith(("sk_live_", "rk_live_"))


def _stripe_catalog_is_valid(data: dict) -> bool:
    expected = {
        os.environ.get("STRIPE_PRICE_ID"),
        os.environ.get("STRIPE_COMPUTE_PRICE_ID"),
    }
    return None not in expected and _stripe_price_ids(data) == expected


def deliver_pending_notifications(limit: int = 100) -> int:
    if not resend.api_key:
        return 0
    response = (
        get_client()
        .table("notification_outbox")
        .select("id,user_id,template,payload")
        .is_("sent_at", "null")
        .is_("abandoned_at", "null")
        .order("created_at")
        .limit(limit)
        .execute()
    )
    delivered = 0
    for notification in response.data or []:
        recipient = None
        if notification["user_id"]:
            user = get_client().auth.admin.get_user_by_id(notification["user_id"])
            recipient = user.user.email if user and user.user else None
        if not recipient:
            get_client().table("notification_outbox").update(
                {
                    "delivery_attempts": 5,
                    "last_error": "Notification recipient is unavailable.",
                    "abandoned_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", notification["id"]).is_("sent_at", "null").execute()
            continue
        payload = notification.get("payload") or {}
        command_type = str(payload.get("command_type") or "")
        template = str(notification.get("template") or "")
        status = template.removeprefix("run_")
        if (
            not command_type
            or not template.startswith("run_")
            or status not in {"succeeded", "failed", "cancelled"}
        ):
            get_client().table("notification_outbox").update(
                {
                    "delivery_attempts": 5,
                    "last_error": "Notification content is invalid.",
                    "abandoned_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", notification["id"]).is_("sent_at", "null").execute()
            continue
        if command_type.startswith("analysis."):
            outcome = "complete" if status == "succeeded" else status
            subject = f"Kusama analysis {outcome}"
            description = f"Your {command_type.removeprefix('analysis.')} analysis is now {status}."
        elif command_type == "training.start":
            outcome = "complete" if status == "succeeded" else status
            subject = f"Kusama model build {outcome}"
            description = f"Your model build is now {status}."
        else:
            subject = f"Kusama run {status}"
            description = f"Your {command_type} run is now {status}."
        studio_url = f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/studio"
        try:
            resend.Emails.send(
                params={
                    "from": os.environ.get(
                        "KUSAMA_EMAIL_FROM", "Kusama <onboarding@resend.dev>"
                    ),
                    "to": [recipient],
                    "subject": subject,
                    "html": (
                        f"<p>{escape(description)}</p>"
                        f'<p><a href="{escape(studio_url, quote=True)}">Open Kusama Studio</a></p>'
                    ),
                },
                options={"idempotency_key": f"run-notification/{notification['id']}"},
            )
        except Exception:
            logger.exception(
                "Unable to deliver run notification %s", notification["id"]
            )
            (
                get_client()
                .rpc(
                    "record_notification_delivery_failure",
                    {
                        "p_notification_id": notification["id"],
                        "p_error": "Transactional email delivery failed.",
                    },
                )
                .execute()
            )
            continue
        get_client().table("notification_outbox").update(
            {
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "last_error": None,
            }
        ).eq("id", notification["id"]).is_("sent_at", "null").execute()
        delivered += 1
    return delivered


def deliver_pending_compute_usage(limit: int = 100) -> int:
    event_name = os.environ.get("STRIPE_COMPUTE_METER_EVENT_NAME")
    if not stripe.api_key or not event_name:
        return 0
    worker_id = str(uuid4())
    response = (
        get_client()
        .rpc(
            "claim_billing_usage_events",
            {"p_worker_id": worker_id, "p_limit": limit},
        )
        .execute()
    )
    delivered = 0
    for event in response.data or []:
        run_id = str(event["run_id"])
        try:
            stripe.billing.MeterEvent.create(
                event_name=event_name,
                identifier=run_id,
                payload={
                    "stripe_customer_id": event["stripe_customer_id"],
                    "value": str(event["amount_microusd"]),
                },
                idempotency_key=f"compute-run-{run_id}",
            )
        except Exception:
            logger.exception("Unable to report compute usage for run %s", run_id)
            get_client().rpc(
                "release_billing_usage_event",
                {
                    "p_run_id": run_id,
                    "p_worker_id": worker_id,
                    "p_error": "Stripe meter reporting failed.",
                },
            ).execute()
            continue
        completion = (
            get_client()
            .rpc(
                "complete_billing_usage_event",
                {"p_run_id": run_id, "p_worker_id": worker_id},
            )
            .execute()
        )
        if completion and completion.data:
            delivered += 1
        else:
            logger.error(
                "Compute usage was sent but its claim could not be completed for run %s",
                run_id,
            )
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
        "budget": budget.data if budget else None,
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


@router.get("/connections/{connection_id}/drive-files")
def list_drive_files(
    connection_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    connection = (
        get_client()
        .table("connections")
        .select("id,project_id,provider,toolkit,external_account_id,status")
        .eq("id", connection_id)
        .maybe_single()
        .execute()
    )
    if not connection.data or connection.data.get("toolkit") != "googledrive":
        raise HTTPException(404, "Google Drive connection not found")
    _active_project(user_id, connection.data["project_id"])
    if connection.data.get("provider") != "composio" or connection.data.get(
        "status"
    ) != "active":
        raise HTTPException(409, "Google Drive connection is not active")
    try:
        result = composio_client().tools.execute(
            "GOOGLEDRIVE_FIND_FILE",
            version=toolkit_version("googledrive"),
            user_id=user_id,
            connected_account_id=connection.data["external_account_id"],
            arguments={"q": "trashed = false", "page_size": 100},
        )
    except Exception as error:
        raise HTTPException(503, "Google Drive files are unavailable") from error
    if not result.get("successful"):
        raise HTTPException(503, "Google Drive files are unavailable")
    payload = result.get("data")
    if isinstance(payload, dict):
        candidates = payload.get("files") or payload.get("items") or payload.get(
            "data", []
        )
    else:
        candidates = payload or []
    allowed_suffixes = (".csv", ".parquet", ".pq", ".xlsx", ".xls")
    files = []
    for item in candidates if isinstance(candidates, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("filename") or "")
        file_id = item.get("id") or item.get("file_id")
        if not file_id or not name.lower().endswith(allowed_suffixes):
            continue
        files.append(
            {
                "id": str(file_id),
                "name": name,
                "mime_type": item.get("mimeType") or item.get("mime_type"),
                "modified_time": item.get("modifiedTime")
                or item.get("modified_time"),
                "size_bytes": item.get("size"),
            }
        )
    return {"files": files[:100]}


RESOURCE_TABLES = {
    "experiments": "experiments",
    "models": "model_versions",
    "deployments": "deployments",
}

DEPENDENCY_LABELS = {
    "batch_predictions": "batch predictions",
    "deployment_history": "deployment history",
    "deployments": "deployments",
    "model_versions": "model versions",
    "prediction_events": "prediction events",
}


def _delete_dependency_message(error: APIError) -> str:
    for text in (error.message, error.details):
        if not text:
            continue
        tables = re.findall(r'on table "([^"]+)"', text)
        for table in reversed(tables):
            label = DEPENDENCY_LABELS.get(table)
            if label:
                return f"Delete dependent resources first: {label}."
    return "Delete dependent resources first before deleting this resource."


@router.delete(
    "/projects/{project_id}/resources/{resource_type}/{resource_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_project_resource(
    project_id: str,
    resource_type: str,
    resource_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    table = RESOURCE_TABLES.get(resource_type)
    if table is None:
        raise HTTPException(404, "Resource type not found")
    _active_project(user_id, project_id)
    resource = (
        get_client()
        .table(table)
        .select("id,project_id")
        .eq("id", resource_id)
        .eq("project_id", project_id)
        .maybe_single()
        .execute()
    )
    if not resource.data:
        raise HTTPException(404, "Resource not found")
    try:
        get_client().table(table).delete().eq("id", resource_id).eq(
            "project_id", project_id
        ).execute()
    except APIError as error:
        if error.code == "23503":
            raise HTTPException(409, _delete_dependency_message(error)) from error
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
        "key_prefix": response.data[0]["key_prefix"],
        "name": response.data[0]["name"],
        "rate_limit_per_minute": response.data[0]["rate_limit_per_minute"],
        "expires_at": response.data[0]["expires_at"],
        "revoked_at": response.data[0]["revoked_at"],
        "created_at": response.data[0]["created_at"],
    }


@router.get("/deployments/{deployment_id}/prediction-config")
def prediction_config(
    deployment_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    deployment = (
        get_client()
        .table("deployments")
        .select("id,project_id,name,status,active_model_version_id")
        .eq("id", deployment_id)
        .single()
        .execute()
    )
    if not deployment.data:
        raise HTTPException(404, "Deployment not found")
    _active_project(user_id, deployment.data["project_id"])
    model_id = deployment.data.get("active_model_version_id")
    model = None
    if model_id:
        model_response = (
            get_client()
            .table("model_versions")
            .select("id,name,version,task,input_schema,output_schema")
            .eq("id", model_id)
            .maybe_single()
            .execute()
        )
        model = model_response.data
    keys = (
        get_client()
        .table("prediction_api_keys")
        .select(
            "id,name,key_prefix,rate_limit_per_minute,expires_at,revoked_at,created_at"
        )
        .eq("deployment_id", deployment_id)
        .order("created_at", desc=True)
        .execute()
    )
    endpoint_path = f"/predict/{deployment_id}"
    base_url = _inference_base_url()
    return {
        "deployment_id": deployment.data["id"],
        "name": deployment.data["name"],
        "status": deployment.data["status"],
        "active_model_version_id": model_id,
        "endpoint_path": endpoint_path,
        "endpoint_url": f"{base_url}{endpoint_path}" if base_url else None,
        "model": model,
        "api_keys": keys.data or [],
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
    entitlement = _account_entitlement(user_id)
    if entitlement["plan"] == "admin":
        raise HTTPException(409, "Admin accounts already have unlimited access")
    if entitlement["plan"] == "pro":
        raise HTTPException(409, "Use the billing portal to manage this subscription")
    price = os.environ.get("STRIPE_PRICE_ID")
    compute_price = os.environ.get("STRIPE_COMPUTE_PRICE_ID")
    if not stripe.api_key or not price or not compute_price:
        raise HTTPException(503, "Billing is not configured")
    values = {
        "mode": "subscription",
        "line_items": [
            {"price": price, "quantity": 1},
            {"price": compute_price},
        ],
        "success_url": f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/settings?billing=success",
        "cancel_url": f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/settings?billing=cancelled",
        "client_reference_id": user_id,
        "allow_promotion_codes": True,
        "metadata": {"user_id": user_id, "workspace_id": context.workspace_id},
        "subscription_data": {
            "metadata": {"user_id": user_id, "workspace_id": context.workspace_id}
        },
    }
    if customer_id := entitlement.get("stripe_customer_id"):
        values["customer"] = customer_id
    else:
        auth_user = get_client().auth.admin.get_user_by_id(user_id)
        if auth_user and auth_user.user and auth_user.user.email:
            values["customer_email"] = auth_user.user.email
    idempotency_window = int(datetime.now(timezone.utc).timestamp()) // 1800
    session = stripe.checkout.Session.create(
        **values,
        idempotency_key=f"checkout-{user_id}-{idempotency_window}",
    )
    return {"url": session.url}


@router.get("/billing/status")
def read_billing_status(
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    entitlement = _account_entitlement(user_id)
    return {
        **{
            key: value
            for key, value in entitlement.items()
            if not key.startswith("stripe_")
        },
        "checkout_configured": bool(
            stripe.api_key
            and os.environ.get("STRIPE_PRICE_ID")
            and os.environ.get("STRIPE_COMPUTE_PRICE_ID")
        ),
        "portal_available": bool(entitlement.get("stripe_customer_id")),
    }


@router.post("/billing/portal")
def create_billing_portal(
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    context = get_active_project(user_id)
    if context.role != "owner":
        raise HTTPException(403, "Workspace owner access is required")
    entitlement = _account_entitlement(user_id)
    customer_id = entitlement.get("stripe_customer_id")
    if not stripe.api_key or not customer_id:
        raise HTTPException(409, "No Stripe subscription is available to manage")
    session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=f"{os.environ.get('WEB_URL', 'http://localhost:3000')}/settings",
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
    event_data = _stripe_dict(event)
    if bool(event_data.get("livemode", False)) != _stripe_expected_livemode():
        logger.warning("Ignored Stripe webhook from the wrong API mode")
        return {"received": True}
    if event_data["type"] in {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "customer.subscription.paused",
        "customer.subscription.resumed",
    }:
        data = _stripe_dict(event_data["data"]["object"])
        if event_data["type"] != "customer.subscription.deleted" and (
            subscription_id := _stripe_object_id(data.get("id"))
        ):
            try:
                data = _stripe_dict(
                    stripe.Subscription.retrieve(
                        subscription_id,
                        expand=["items.data.price"],
                    )
                )
            except stripe.StripeError as error:
                logger.exception(
                    "Unable to reconcile Stripe subscription %s", subscription_id
                )
                raise HTTPException(
                    503, "Billing subscription could not be reconciled"
                ) from error
        metadata = data.get("metadata") or {}
        user_id = metadata.get("user_id") or data.get("client_reference_id")
        workspace_id = metadata.get("workspace_id")
        subscription_event = event_data["type"].startswith("customer.subscription.")
        subscription_status = data.get("status", "inactive")
        subscription_id = (
            data.get("id") if subscription_event else data.get("subscription")
        )
        if user_id and isinstance(event_data.get("created"), (int, float)):
            catalog_valid = _stripe_catalog_is_valid(data)
            is_paid = subscription_status in {"active", "trialing"} and catalog_valid
            if subscription_status in {"active", "trialing"} and not catalog_valid:
                logger.error(
                    "Subscription %s does not contain the configured Kusama prices",
                    subscription_id,
                )
            result = (
                get_client()
                .rpc(
                    "apply_billing_event",
                    {
                        "p_event_id": event_data["id"],
                        "p_event_type": event_data["type"],
                        "p_event_created": int(event_data["created"]),
                        "p_livemode": bool(event_data.get("livemode", False)),
                        "p_user_id": user_id,
                        "p_workspace_id": workspace_id,
                        "p_plan": "pro" if is_paid else "free",
                        "p_subscription_status": subscription_status,
                        "p_customer_id": _stripe_object_id(data.get("customer")),
                        "p_subscription_id": _stripe_object_id(subscription_id),
                        "p_price_id": (
                            os.environ.get("STRIPE_PRICE_ID") if catalog_valid else None
                        ),
                        "p_current_period_end": (
                            _stripe_period_end(data) if subscription_event else None
                        ),
                        "p_cancel_at_period_end": bool(
                            data.get("cancel_at_period_end", False)
                        ),
                    },
                )
                .execute()
            )
            if result is None:
                raise HTTPException(503, "Billing event could not be persisted")
        elif user_id:
            logger.error(
                "Stripe webhook %s has no valid creation time", event_data["id"]
            )
    return {"received": True}
