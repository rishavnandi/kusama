from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import urlopen
from uuid import UUID, uuid4

from postgrest.exceptions import APIError
from supabase import Client, create_client
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_fixed

from kusama.datasets import profile_dataset
from kusama.resilience import retry_transient, with_transient_retries

BUCKET = "datasets"
logger = logging.getLogger(__name__)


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


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "dataset"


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
    response = (
        get_client().rpc("get_project_catalog", {"p_user_id": user_id}).execute()
    )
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


def _create_pending_dataset_record(
    name: str,
    source_filename: str,
    size_bytes: int,
    user_id: str,
    idempotency_key: str | None = None,
) -> DatasetUploadIntent:
    client = get_client()
    if idempotency_key:
        existing = (
            client.table("dataset_versions")
            .select("id,dataset_id,source_path,source_format")
            .eq("upload_key", idempotency_key)
            .maybe_single()
            .execute()
        )
        if existing and existing.data:
            dataset = get_dataset(existing.data["id"], user_id, write=True)
            return DatasetUploadIntent(
                version_id=existing.data["id"],
                dataset_id=existing.data["dataset_id"],
                upload_path=existing.data["source_path"],
                source_format=existing.data["source_format"],
                status=dataset["status"],
            )
    project = get_active_project(user_id)
    if project.role not in {"owner", "editor"}:
        raise WorkspacePermissionError("Workspace write access is required")
    dataset_id = uuid4()
    version_id = uuid4()
    extension = Path(source_filename).suffix.lower()
    prefix = f"{project.workspace_id}/{dataset_id}/{version_id}"
    source_path = f"{prefix}/original{extension}"
    normalized_path = f"{prefix}/normalized.parquet"
    try:
        client.table("datasets").insert(
            {
                "id": str(dataset_id),
                "project_id": project.project_id,
                "name": name,
                "slug": f"{_slugify(name)}-{str(dataset_id)[:8]}",
            }
        ).execute()
        client.table("dataset_versions").insert(
            {
                "id": str(version_id),
                "dataset_id": str(dataset_id),
                "version_number": 1,
                "status": "processing",
                "source_filename": source_filename,
                "source_format": extension.removeprefix("."),
                "source_path": source_path,
                "normalized_path": normalized_path,
                "row_count": 0,
                "column_count": 0,
                "size_bytes": size_bytes,
                "completeness": 0,
                "duplicate_percentage": 0,
                "preview": [],
                "upload_key": idempotency_key,
            }
        ).execute()
        return DatasetUploadIntent(
            version_id=str(version_id),
            dataset_id=str(dataset_id),
            upload_path=source_path,
            source_format=extension.removeprefix("."),
            status="processing",
        )
    except APIError as error:
        if error.code == "23505" and idempotency_key:
            existing = (
                client.table("dataset_versions")
                .select("id,dataset_id,source_path,source_format")
                .eq("upload_key", idempotency_key)
                .maybe_single()
                .execute()
            )
            if existing and existing.data:
                dataset = get_dataset(existing.data["id"], user_id, write=True)
                return DatasetUploadIntent(
                    version_id=existing.data["id"],
                    dataset_id=existing.data["dataset_id"],
                    upload_path=existing.data["source_path"],
                    source_format=existing.data["source_format"],
                    status=dataset["status"],
                )
        logger.exception("Failed to create dataset version %s", version_id)
        try:
            retry_transient(
                lambda: (
                    client.table("datasets")
                    .delete()
                    .eq("id", str(dataset_id))
                    .execute()
                )
            )
        except Exception:
            logger.exception("Failed to clean up dataset %s", dataset_id)
        raise
    except Exception:
        logger.exception("Failed to create dataset version %s", version_id)
        try:
            retry_transient(
                lambda: (
                    client.table("datasets")
                    .delete()
                    .eq("id", str(dataset_id))
                    .execute()
                )
            )
        except Exception:
            logger.exception("Failed to clean up dataset %s", dataset_id)
        raise


def create_pending_dataset(
    name: str,
    source_filename: str,
    source: Path,
    user_id: str,
) -> str:
    client = get_client()
    project = get_active_project(user_id)
    if project.role not in {"owner", "editor"}:
        raise WorkspacePermissionError("Workspace write access is required")
    dataset_id = uuid4()
    version_id = uuid4()
    extension = source.suffix.lower()
    prefix = f"{project.workspace_id}/{dataset_id}/{version_id}"
    source_path = f"{prefix}/original{extension}"
    normalized_path = f"{prefix}/normalized.parquet"
    uploaded = False
    try:
        client.storage.from_(BUCKET).upload(
            source_path,
            source,
            {
                "content-type": (
                    "text/csv"
                    if extension == ".csv"
                    else "application/vnd.apache.parquet"
                )
            },
        )
        uploaded = True
        client.table("datasets").insert(
            {
                "id": str(dataset_id),
                "project_id": project.project_id,
                "name": name,
                "slug": f"{_slugify(name)}-{str(dataset_id)[:8]}",
            }
        ).execute()
        client.table("dataset_versions").insert(
            {
                "id": str(version_id),
                "dataset_id": str(dataset_id),
                "version_number": 1,
                "status": "processing",
                "source_filename": source_filename,
                "source_format": extension.removeprefix("."),
                "source_path": source_path,
                "normalized_path": normalized_path,
                "row_count": 0,
                "column_count": 0,
                "size_bytes": source.stat().st_size,
                "completeness": 0,
                "duplicate_percentage": 0,
                "preview": [],
            }
        ).execute()
        return str(version_id)
    except Exception:
        logger.exception("Failed to create dataset version %s", version_id)
        if uploaded:
            try:
                retry_transient(
                    lambda: client.storage.from_(BUCKET).remove([source_path])
                )
            except Exception:
                logger.exception(
                    "Failed to clean up uploaded source %s", source_path
                )
        try:
            retry_transient(
                lambda: (
                    client.table("datasets")
                    .delete()
                    .eq("id", str(dataset_id))
                    .execute()
                )
            )
        except Exception:
            logger.exception("Failed to clean up dataset %s", dataset_id)
        raise


def create_dataset_upload_intent(
    name: str,
    source_filename: str,
    size_bytes: int,
    user_id: str,
    idempotency_key: str,
) -> DatasetUploadIntent:
    return _create_pending_dataset_record(
        name, source_filename, size_bytes, user_id, idempotency_key
    )


@with_transient_retries
def finalize_dataset_upload(version_id: str, user_id: str) -> bool:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] != "processing":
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
    metadata = object_info.get("metadata") or {}
    content_type = object_info.get("contentType") or metadata.get("mimetype")
    if content_type not in expected_types[dataset["source_format"]]:
        raise ValueError("Dataset upload format does not match its intent")
    signed_url = storage.create_signed_url(dataset["source_path"], 60)
    if not signed_url or not signed_url.get("signedURL"):
        raise ValueError("Dataset upload is incomplete")
    response = (
        get_client()
        .table("dataset_versions")
        .update({"ingestion_claimed_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", version_id)
        .eq("status", "processing")
        .is_("ingestion_claimed_at", "null")
        .select("id")
        .execute()
    )
    return bool(response and response.data)


@with_transient_retries
def cancel_dataset_upload(version_id: str, user_id: str) -> None:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] != "processing" or dataset.get("ingestion_claimed_at"):
        return
    get_client().storage.from_(BUCKET).remove([dataset["source_path"]])
    mark_dataset_failed(version_id, "Dataset upload was cancelled.")


@with_transient_retries
def mark_dataset_failed(version_id: str, message: str) -> None:
    get_client().table("dataset_versions").update(
        {
            "status": "failed",
            "error_message": message,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("id", version_id).execute()


def process_dataset_version(version_id: str, user_id: str) -> str:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] == "ready":
        return version_id

    extension = f".{dataset['source_format']}"
    with TemporaryDirectory() as directory:
        source = Path(directory) / f"source{extension}"
        normalized = Path(directory) / "normalized.parquet"
        _download_storage_object(dataset["source_path"], source)
        profile = profile_dataset(source, normalized)

        client = get_client()
        retry_transient(
            lambda: client.storage.from_(BUCKET).upload(
                dataset["normalized_path"],
                normalized,
                {
                    "content-type": "application/vnd.apache.parquet",
                    "upsert": "true",
                },
            )
        )
        retry_transient(
            lambda: (
                client.table("dataset_columns")
                .delete()
                .eq("dataset_version_id", version_id)
                .execute()
            )
        )
        if profile.columns:
            client.table("dataset_columns").insert(
                [
                    {
                        "dataset_version_id": version_id,
                        "position": position,
                        "name": column.name,
                        "data_type": column.type,
                        "null_percentage": column.null_percentage,
                        "unique_count": column.unique_count,
                        "sample": column.sample,
                    }
                    for position, column in enumerate(profile.columns)
                ]
            ).execute()
        retry_transient(
            lambda: (
                client.table("dataset_versions")
                .update(
                    {
                        "status": "ready",
                        "error_message": None,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "row_count": profile.row_count,
                        "column_count": profile.column_count,
                        "size_bytes": profile.size_bytes,
                        "completeness": profile.completeness,
                        "duplicate_percentage": profile.duplicate_percentage,
                        "preview": profile.preview,
                    }
                )
                .eq("id", version_id)
                .execute()
            )
        )
    return version_id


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
def _download_storage_object(path: str, destination: Path) -> None:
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
        _download_storage_object(dataset["normalized_path"], Path(temporary.name))
        temporary.flush()
        return temporary
    except Exception:
        temporary.close()
        raise
