from __future__ import annotations

import logging
import os
from hashlib import sha256
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from uuid import UUID

from postgrest.exceptions import APIError
from supabase import Client, create_client
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_fixed

from kusama.resilience import retry_transient, with_transient_retries

BUCKET = "datasets"
logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DatasetNotFoundError(Exception):
    pass


class WorkspacePermissionError(Exception):
    pass


class ProjectNotFoundError(Exception):
    pass


class WorkspaceNotFoundError(Exception):
    pass


class AgentThreadBusyError(Exception):
    pass


class AgentThreadLeaseLostError(Exception):
    pass


@dataclass(frozen=True)
class ProjectContext:
    workspace_id: str
    project_id: str
    role: str


@dataclass(frozen=True)
class DatasetUploadIntent:
    version_id: str
    dataset_id: str
    upload_path: str
    source_format: str
    status: str


@lru_cache(maxsize=1)
def get_client() -> Client:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured"
        )
    return create_client(url, key)


@with_transient_retries
def ensure_personal_project(user_id: str) -> ProjectContext:
    response = (
        get_client().rpc("ensure_personal_project", {"p_user_id": user_id}).execute()
    )
    data = response.data[0] if isinstance(response.data, list) else response.data
    if not data:
        raise RuntimeError("Supabase did not return a personal project")
    return ProjectContext(
        workspace_id=data["workspace_id"],
        project_id=data["project_id"],
        role=data["role"],
    )


@with_transient_retries
def get_project_catalog(user_id: str) -> dict:
    response = get_client().rpc("get_project_catalog", {"p_user_id": user_id}).execute()
    if response is None or not response.data:
        raise RuntimeError("Supabase did not return a project catalog")
    return response.data


@with_transient_retries
def get_active_project(user_id: str) -> ProjectContext:
    response = (
        get_client()
        .rpc("ensure_user_project_context", {"p_user_id": user_id})
        .execute()
    )
    data = response.data[0] if isinstance(response.data, list) else response.data
    if not data:
        raise RuntimeError("Supabase did not return an active project context")
    return ProjectContext(
        workspace_id=data["workspace_id"],
        project_id=data["project_id"],
        role=data["role"],
    )


def _project_rpc(name: str, values: dict) -> object:
    try:
        response = get_client().rpc(name, values).execute()
    except APIError as error:
        if error.code == "P0002":
            if name == "create_project":
                raise WorkspaceNotFoundError("Workspace not found") from error
            raise ProjectNotFoundError("Project not found") from error
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace write access is required"
            ) from error
        if error.code in {"22023", "22P02", "23514"}:
            raise ValueError("Invalid project request") from error
        raise
    return response.data if response is not None else None


def create_workspace(user_id: str, workspace_name: str, project_name: str) -> str:
    project_id = _project_rpc(
        "create_workspace_with_project",
        {
            "p_user_id": user_id,
            "p_workspace_name": workspace_name,
            "p_project_name": project_name,
        },
    )
    if not project_id:
        raise RuntimeError("Supabase did not return the created project")
    return str(project_id)


def create_project(user_id: str, workspace_id: str, name: str) -> str:
    project_id = _project_rpc(
        "create_project",
        {
            "p_user_id": user_id,
            "p_workspace_id": workspace_id,
            "p_name": name,
        },
    )
    if not project_id:
        raise RuntimeError("Supabase did not return the created project")
    return str(project_id)


def activate_project(user_id: str, project_id: str) -> None:
    _project_rpc(
        "activate_project",
        {"p_user_id": user_id, "p_project_id": project_id},
    )


def rename_project(user_id: str, project_id: str, name: str) -> None:
    _project_rpc(
        "rename_project",
        {"p_user_id": user_id, "p_project_id": project_id, "p_name": name},
    )


def archive_project(user_id: str, project_id: str) -> None:
    _project_rpc(
        "archive_project",
        {"p_user_id": user_id, "p_project_id": project_id},
    )


@with_transient_retries
def create_dataset_upload_intent(
    name: str,
    source_filename: str,
    size_bytes: int,
    user_id: str,
    idempotency_key: str,
) -> DatasetUploadIntent:
    project = get_active_project(user_id)
    if project.role not in {"owner", "editor"}:
        raise WorkspacePermissionError("Workspace write access is required")
    extension = Path(source_filename).suffix.lower()
    scoped_key = sha256(
        f"{user_id}:{project.project_id}:{idempotency_key}".encode()
    ).hexdigest()
    try:
        response = (
            get_client()
            .rpc(
                "create_dataset_upload_intent",
                {
                    "p_user_id": user_id,
                    "p_workspace_id": project.workspace_id,
                    "p_project_id": project.project_id,
                    "p_name": name,
                    "p_source_filename": source_filename,
                    "p_source_format": extension.removeprefix("."),
                    "p_size_bytes": size_bytes,
                    "p_upload_key": scoped_key,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace write access is required"
            ) from error
        if error.code in {"22023", "23503", "23514"}:
            raise ValueError("Invalid dataset upload request") from error
        raise
    data = (
        response.data[0]
        if response and isinstance(response.data, list)
        else response.data
    )
    if not data:
        raise RuntimeError("Supabase did not return a dataset upload intent")
    return DatasetUploadIntent(
        version_id=str(data["version_id"]),
        dataset_id=str(data["dataset_id"]),
        upload_path=data["upload_path"],
        source_format=data["source_format"],
        status=data["status"],
    )


@with_transient_retries
def finalize_dataset_upload(version_id: str, user_id: str) -> bool:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["upload_status"] == "uploaded" and dataset.get("ingestion_claimed_at"):
        return not bool(dataset.get("ingestion_dispatched_at"))
    if dataset["status"] != "processing" or dataset["upload_status"] != "pending":
        raise ValueError("Dataset upload is no longer pending")
    storage = get_client().storage.from_(BUCKET)
    object_info = storage.info(dataset["source_path"])
    if not object_info:
        raise ValueError("Dataset upload is incomplete")
    if int(object_info.get("size", -1)) != int(dataset["size_bytes"]):
        raise ValueError("Dataset upload size does not match its intent")
    expected_types = {
        "csv": {"text/csv", "application/csv", "application/octet-stream"},
        "parquet": {
            "application/vnd.apache.parquet",
            "application/octet-stream",
        },
    }
    content_type = object_info.get("content_type")
    if content_type not in expected_types[dataset["source_format"]]:
        raise ValueError("Dataset upload format does not match its intent")
    signed_url = storage.create_signed_url(dataset["source_path"], 60)
    if not signed_url or not signed_url.get("signedURL"):
        raise ValueError("Dataset upload is incomplete")
    response = (
        get_client()
        .table("dataset_versions")
        .update(
            {
                "upload_status": "uploaded",
                "ingestion_claimed_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        .eq("id", version_id)
        .eq("status", "processing")
        .eq("upload_status", "pending")
        .is_("ingestion_claimed_at", "null")
        .select("id")
        .execute()
    )
    if response and response.data:
        return True
    current = get_dataset(version_id, user_id, write=True)
    if current.get("upload_status") == "uploaded" and current.get(
        "ingestion_claimed_at"
    ):
        return not bool(current.get("ingestion_dispatched_at"))
    raise ValueError("Dataset upload is no longer pending")


@with_transient_retries
def mark_dataset_dispatched(version_id: str) -> None:
    response = (
        get_client()
        .table("dataset_versions")
        .update({"ingestion_dispatched_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", version_id)
        .eq("upload_status", "uploaded")
        .select("id")
        .execute()
    )
    if not response or not response.data:
        raise RuntimeError("Dataset ingestion dispatch could not be recorded")


@with_transient_retries
def cancel_dataset_upload(version_id: str, user_id: str) -> bool:
    dataset = get_dataset(version_id, user_id, write=True)
    upload_status = dataset.get("upload_status")
    if upload_status == "cancelled":
        return True
    if upload_status == "pending":
        response = (
            get_client()
            .table("dataset_versions")
            .update({"upload_status": "cancelling"})
            .eq("id", version_id)
            .eq("status", "processing")
            .eq("upload_status", "pending")
            .is_("ingestion_claimed_at", "null")
            .select("id")
            .execute()
        )
        if not response or not response.data:
            dataset = get_dataset(version_id, user_id, write=True)
            upload_status = dataset.get("upload_status")
        else:
            upload_status = "cancelling"
    if upload_status not in {"pending", "cancelling"}:
        return upload_status == "cancelled"
    if upload_status == "pending":
        return False

    get_client().storage.from_(BUCKET).remove([dataset["source_path"]])
    response = (
        get_client()
        .table("dataset_versions")
        .update(
            {
                "status": "failed",
                "upload_status": "cancelled",
                "error_message": "Dataset upload was cancelled.",
            }
        )
        .eq("id", version_id)
        .eq("upload_status", "cancelling")
        .select("id")
        .execute()
    )
    if response and response.data:
        return True
    current = get_dataset(version_id, user_id, write=True)
    if current.get("upload_status") == "cancelled":
        return True
    raise RuntimeError("Dataset upload cancellation could not be finalized")


@with_transient_retries
def mark_dataset_failed(version_id: str, message: str) -> None:
    get_client().table("dataset_versions").update(
        {
            "status": "failed",
            "error_message": message,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("id", version_id).execute()


@with_transient_retries
def record_dataset_ingestion_step(
    version_id: str,
    step: str,
    percentage: int,
    *,
    run_id: str | None = None,
    source_checksum: str | None = None,
) -> None:
    values: dict[str, object] = {
        "ingestion_step": step,
        "ingestion_progress": percentage,
    }
    if run_id is not None:
        values["ingestion_run_id"] = run_id
        get_client().table("dataset_versions").update(
            {"ingestion_started_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", version_id).eq("status", "processing").is_(
            "ingestion_started_at", "null"
        ).execute()
    if source_checksum is not None:
        values["source_checksum"] = source_checksum
    response = (
        get_client()
        .table("dataset_versions")
        .update(values)
        .eq("id", version_id)
        .eq("status", "processing")
        .select("id")
        .execute()
    )
    if not response or not response.data:
        raise ValueError("Dataset ingestion is not active")


@with_transient_retries
def finalize_dataset_ingestion(
    version_id: str,
    profile: dict,
    preview: list[dict],
) -> None:
    response = (
        get_client()
        .rpc(
            "finalize_dataset_ingestion",
            {
                "p_version_id": version_id,
                "p_profile": profile,
                "p_preview": preview,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Dataset ingestion is not active")


@with_transient_retries
def mark_dataset_ingestion_failed(version_id: str, message: str) -> None:
    get_client().rpc(
        "fail_dataset_ingestion",
        {"p_version_id": version_id, "p_error_message": message},
    ).execute()


@with_transient_retries
def mark_dataset_ingestion_cancelled(version_id: str, user_id: str) -> None:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] == "ready":
        raise ValueError("Dataset ingestion has already completed")
    if dataset.get("failure_category") == "cancelled":
        return
    completed_at = _utc_now()
    started_at = dataset.get("ingestion_started_at")
    runtime_ms = 0
    if started_at:
        started = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        runtime_ms = max(0, int((completed_at - started).total_seconds() * 1000))
    response = (
        get_client()
        .table("dataset_versions")
        .update(
            {
                "status": "failed",
                "ingestion_step": "cancelled",
                "failure_category": "cancelled",
                "error_message": "Dataset ingestion was cancelled.",
                "ingestion_completed_at": completed_at.isoformat(),
                "ingestion_runtime_ms": runtime_ms,
            }
        )
        .eq("id", version_id)
        .eq("status", "processing")
        .select("id")
        .execute()
    )
    if not response or not response.data:
        current = get_dataset(version_id, user_id, write=True)
        if current.get("failure_category") != "cancelled":
            raise ValueError("Dataset ingestion has already completed")


def get_dataset(version_id: str, user_id: str, *, write: bool = False) -> dict:
    UUID(version_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("dataset_versions")
            .select(
                "*,datasets!inner(name,slug,projects!inner(workspace_id,archived_at)),"
                "dataset_columns(*)"
            )
            .eq("id", version_id)
            .maybe_single()
            .execute()
        )
    )
    if response is None or response.data is None:
        raise DatasetNotFoundError("Dataset version not found")

    dataset = response.data
    project = dataset["datasets"]["projects"]
    if project["archived_at"] is not None:
        raise DatasetNotFoundError("Dataset version not found")
    workspace_id = project["workspace_id"]
    membership = retry_transient(
        lambda: (
            get_client()
            .table("workspace_members")
            .select("role")
            .eq("workspace_id", workspace_id)
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
    )
    role = membership.data.get("role") if membership and membership.data else None
    if role is None:
        raise DatasetNotFoundError("Dataset version not found")
    if write and role not in {"owner", "editor"}:
        raise WorkspacePermissionError("Workspace write access is required")
    dataset["datasets"].pop("projects")
    return dataset


def list_dataset_versions(version_id: str, user_id: str) -> list[dict]:
    dataset = get_dataset(version_id, user_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("dataset_versions")
            .select(
                "id,version_number,status,row_count,column_count,completeness,"
                "duplicate_percentage,created_at"
            )
            .eq("dataset_id", dataset["dataset_id"])
            .execute()
        )
    )
    return sorted(response.data, key=lambda version: version["version_number"])


@with_transient_retries
def get_or_create_agent_thread(version_id: str, user_id: str) -> dict:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] != "ready":
        raise ValueError("Dataset ingestion must finish before starting an analysis")

    client = get_client()
    response = (
        client.table("agent_threads")
        .select("id,model_messages")
        .eq("dataset_version_id", version_id)
        .eq("owner_id", user_id)
        .maybe_single()
        .execute()
    )
    if response is not None and response.data:
        return response.data

    try:
        created = (
            client.table("agent_threads")
            .insert({"dataset_version_id": version_id, "owner_id": user_id})
            .execute()
        )
        return created.data[0]
    except APIError as error:
        if error.code != "23505":
            raise
        response = (
            client.table("agent_threads")
            .select("id,model_messages")
            .eq("dataset_version_id", version_id)
            .eq("owner_id", user_id)
            .single()
            .execute()
        )
        return response.data


def get_agent_chat(version_id: str, user_id: str) -> dict:
    get_dataset(version_id, user_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("agent_threads")
            .select("id")
            .eq("dataset_version_id", version_id)
            .eq("owner_id", user_id)
            .maybe_single()
            .execute()
        )
    )
    if response is None or not response.data:
        return {"thread_id": None, "messages": []}
    thread_id = response.data["id"]
    messages = retry_transient(
        lambda: (
            get_client()
            .table("agent_messages")
            .select("id,role,content,created_at")
            .eq("thread_id", thread_id)
            .execute()
        )
    ).data
    messages.sort(key=lambda message: (message["created_at"], message["id"]))
    return {"thread_id": thread_id, "messages": messages}


def delete_agent_thread(version_id: str, user_id: str) -> None:
    get_dataset(version_id, user_id, write=True)
    retry_transient(
        lambda: (
            get_client()
            .table("agent_threads")
            .delete()
            .eq("dataset_version_id", version_id)
            .eq("owner_id", user_id)
            .execute()
        )
    )


def append_agent_message(thread_id: str, role: str, content: str) -> dict:
    response = (
        get_client()
        .table("agent_messages")
        .insert({"thread_id": thread_id, "role": role, "content": content})
        .execute()
    )
    return response.data[0]


@retry(
    retry=retry_if_exception_type(AgentThreadBusyError),
    stop=stop_after_delay(30),
    wait=wait_fixed(0.1),
    reraise=True,
)
def claim_agent_thread(thread_id: str, lock_token: str) -> list[dict]:
    response = retry_transient(
        lambda: (
            get_client()
            .rpc(
                "claim_agent_thread",
                {
                    "p_thread_id": thread_id,
                    "p_lock_token": lock_token,
                    "p_lease_seconds": 300,
                },
            )
            .execute()
        )
    )
    if response is None or response.data is None:
        raise AgentThreadBusyError("Agent thread is busy")
    return response.data["model_messages"]


@with_transient_retries
def release_agent_thread(thread_id: str, lock_token: str) -> None:
    get_client().rpc(
        "release_agent_thread",
        {"p_thread_id": thread_id, "p_lock_token": lock_token},
    ).execute()


@with_transient_retries
def update_agent_history(
    thread_id: str,
    lock_token: str,
    messages: list[dict],
) -> None:
    response = (
        get_client()
        .table("agent_threads")
        .update({"model_messages": messages})
        .eq("id", thread_id)
        .eq("lock_token", lock_token)
        .select("id")
        .execute()
    )
    if not response.data:
        raise AgentThreadLeaseLostError("Agent thread lease expired")


@with_transient_retries
def download_storage_object(path: str, destination: Path) -> None:
    signed_url = (
        get_client().storage.from_(BUCKET).create_signed_url(path, 60)["signedURL"]
    )
    if not signed_url:
        raise RuntimeError("Supabase did not return a download URL")
    with urlopen(signed_url, timeout=60) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def download_normalized(version_id: str, user_id: str) -> NamedTemporaryFile:
    dataset = get_dataset(version_id, user_id)
    if dataset["status"] != "ready":
        raise ValueError("Dataset ingestion is not complete")
    temporary = NamedTemporaryFile(suffix=".parquet")
    try:
        download_storage_object(dataset["normalized_path"], Path(temporary.name))
        temporary.flush()
        return temporary
    except Exception:
        temporary.close()
        raise
