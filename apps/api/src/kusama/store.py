from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from hashlib import sha256
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from uuid import UUID

from postgrest.exceptions import APIError
from supabase import Client, create_client
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_fixed

from kusama.resilience import retry_transient, with_transient_retries
from kusama.run_logs import delete_run_logs

BUCKET = "datasets"
ARTIFACT_BUCKET = "artifacts"
MAX_DISTRIBUTION_BYTES = 2 * 1024 * 1024
logger = logging.getLogger(__name__)


class DatasetNotFoundError(Exception):
    pass


class WorkspacePermissionError(Exception):
    pass


class ProjectNotFoundError(Exception):
    pass


class WorkspaceNotFoundError(Exception):
    pass


class WorkspaceDeletionError(Exception):
    pass


class PlanLimitError(Exception):
    pass


class ExecutionLimitError(Exception):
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


@contextmanager
def reserve_expensive_api_operation(
    user_id: str,
    workspace_id: str,
    operation: str,
):
    """Reserve a database-backed slot and always settle it."""
    try:
        response = (
            get_client()
            .rpc(
                "reserve_api_operation",
                {
                    "p_user_id": user_id,
                    "p_workspace_id": workspace_id,
                    "p_operation": operation,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "P0001":
            message = (
                "Remote dataset import quota exceeded"
                if operation == "dataset.remote_import"
                else "Dataset query quota exceeded"
            )
            raise ExecutionLimitError(message) from error
        raise
    reservation_id = response.data if response else None
    if not reservation_id:
        raise RuntimeError("Dataset query quota could not be reserved")
    status = "failed"
    try:
        yield str(reservation_id)
        status = "succeeded"
    finally:
        try:
            get_client().rpc(
                "settle_api_operation",
                {
                    "p_reservation_id": str(reservation_id),
                    "p_status": status,
                },
            ).execute()
        except Exception:
            logger.exception("Unable to settle API operation %s", reservation_id)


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
def reconcile_admin_entitlement(user_id: str, enabled: bool) -> None:
    response = (
        get_client()
        .rpc(
            "reconcile_admin_entitlement",
            {"p_user_id": user_id, "p_enabled": enabled},
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise RuntimeError("Admin entitlement could not be reconciled")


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
    catalog = response.data
    entitlement = (
        get_client().rpc("get_account_entitlement", {"p_user_id": user_id}).execute()
    )
    if entitlement is None or not entitlement.data:
        raise RuntimeError("Supabase did not return account entitlements")
    catalog["entitlement"] = entitlement.data
    saved = (
        get_client()
        .rpc(
            "list_project_saved_analyses",
            {
                "p_user_id": user_id,
                "p_project_id": catalog["active"]["project_id"],
            },
        )
        .execute()
    )
    if saved and saved.data:
        catalog["analyses"] = [*saved.data, *catalog["analyses"]]
    return catalog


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
        if error.code == "P0001" and error.message in {
            "Workspace plan limit reached",
            "Project plan limit reached",
        }:
            raise PlanLimitError(error.message) from error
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
def delete_workspace(workspace_id: str, user_id: str) -> dict:
    """Delete a workspace and its Supabase Storage objects."""
    try:
        UUID(workspace_id)
    except ValueError as error:
        raise ValueError("Invalid workspace request") from error

    values = {"p_workspace_id": workspace_id, "p_user_id": user_id}
    try:
        run_ids_response = get_client().rpc(
            "list_workspace_run_ids", values
        ).execute()
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace owner access is required"
            ) from error
        if error.code == "P0002":
            raise WorkspaceNotFoundError("Workspace not found") from error
        raise
    run_ids = [
        str(item.get("run_id"))
        for item in (run_ids_response.data or [])
        if item.get("run_id")
    ]
    try:
        delete_run_logs(run_ids)
    except RuntimeError as error:
        raise WorkspaceDeletionError(str(error)) from error

    try:
        paths_response = get_client().rpc(
            "list_workspace_storage_objects", values
        ).execute()
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace owner access is required"
            ) from error
        if error.code == "P0002":
            raise WorkspaceNotFoundError("Workspace not found") from error
        raise
    paths_by_bucket: dict[str, set[str]] = {BUCKET: set(), ARTIFACT_BUCKET: set()}
    for item in paths_response.data or []:
        bucket = item.get("bucket_id")
        path = item.get("object_path")
        if bucket in paths_by_bucket and path:
            paths_by_bucket[bucket].add(path)

    for bucket, paths in paths_by_bucket.items():
        sorted_paths = sorted(paths)
        for offset in range(0, len(sorted_paths), 1000):
            try:
                get_client().storage.from_(bucket).remove(
                    sorted_paths[offset : offset + 1000]
                )
            except Exception as error:
                raise WorkspaceDeletionError(
                    "Workspace files could not be deleted"
                ) from error

    try:
        response = get_client().rpc("delete_workspace", values).execute()
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace owner access is required"
            ) from error
        if error.code == "P0002":
            raise WorkspaceNotFoundError("Workspace not found") from error
        if error.code in {"22023", "22P02"}:
            raise ValueError("Invalid workspace request") from error
        raise
    if response is None or not response.data:
        raise WorkspaceDeletionError("Workspace could not be deleted")
    return response.data


@with_transient_retries
def create_dataset_upload_intent(
    name: str,
    source_filename: str,
    size_bytes: int,
    user_id: str,
    idempotency_key: str,
    dataset_id: str | None = None,
) -> DatasetUploadIntent:
    project = None
    scope = dataset_id
    if dataset_id is None:
        project = get_active_project(user_id)
        if project.role not in {"owner", "editor"}:
            raise WorkspacePermissionError("Workspace write access is required")
        scope = project.project_id
    extension = Path(source_filename).suffix.lower()
    scoped_key = sha256(f"{user_id}:{scope}:{idempotency_key}".encode()).hexdigest()
    try:
        rpc_name = (
            "create_dataset_version_upload_intent"
            if dataset_id
            else "create_dataset_upload_intent"
        )
        values = {
            "p_user_id": user_id,
            "p_name": name,
            "p_source_filename": source_filename,
            "p_source_format": extension.removeprefix("."),
            "p_size_bytes": size_bytes,
            "p_upload_key": scoped_key,
        }
        if dataset_id:
            values["p_dataset_id"] = dataset_id
        else:
            assert project is not None
            values.update(
                p_workspace_id=project.workspace_id,
                p_project_id=project.project_id,
            )
        response = get_client().rpc(rpc_name, values).execute()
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
    get_client().rpc(
        "claim_dataset_version_creator",
        {"p_version_id": data["version_id"], "p_user_id": user_id},
    ).execute()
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
def list_pending_dataset_dispatches(limit: int = 100) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=30)
    response = (
        get_client()
        .table("dataset_versions")
        .select("id,created_by,datasets(project_id)")
        .eq("status", "processing")
        .eq("upload_status", "uploaded")
        .not_.is_("ingestion_claimed_at", "null")
        .is_("ingestion_dispatched_at", "null")
        .lte("ingestion_claimed_at", cutoff.isoformat())
        .order("ingestion_claimed_at")
        .limit(limit)
        .execute()
    )
    return response.data if response and response.data else []


@with_transient_retries
def claim_expired_upload_intents(limit: int = 100) -> list[dict]:
    response = (
        get_client().rpc("claim_expired_upload_intents", {"p_limit": limit}).execute()
    )
    if not response or not isinstance(response.data, list):
        raise RuntimeError("Expired upload intents returned an invalid response")
    return response.data


@with_transient_retries
def list_upload_cleanup_outbox(limit: int = 100) -> list[dict]:
    response = (
        get_client().rpc("list_upload_cleanup_outbox", {"p_limit": limit}).execute()
    )
    if not response or not isinstance(response.data, list):
        raise RuntimeError("Upload cleanup outbox returned an invalid response")
    return response.data


@with_transient_retries
def list_run_output_cleanup_outbox(limit: int = 100) -> list[dict]:
    response = (
        get_client()
        .rpc("list_run_output_cleanup_outbox", {"p_limit": limit})
        .execute()
    )
    if not response or not isinstance(response.data, list):
        raise RuntimeError("Derived cleanup outbox returned an invalid response")
    return response.data


def _validated_cleanup_paths(
    value: object, *, allow_empty: bool = False
) -> list[str]:
    if (
        not isinstance(value, list)
        or (not value and not allow_empty)
        or any(not isinstance(path, str) or not path for path in value)
    ):
        raise RuntimeError("Cleanup paths are invalid")
    return list(dict.fromkeys(value))


@with_transient_retries
def cleanup_expired_upload(item: dict) -> None:
    version_id = str(item["dataset_version_id"])
    paths = _validated_cleanup_paths(item.get("object_paths"))
    try:
        get_client().storage.from_(BUCKET).remove(paths)
    except Exception as error:
        get_client().rpc(
            "complete_upload_cleanup",
            {
                "p_dataset_version_id": version_id,
                "p_error": "Storage object deletion failed.",
            },
        ).execute()
        raise RuntimeError("Expired upload object could not be deleted") from error
    response = (
        get_client()
        .rpc(
            "complete_upload_cleanup",
            {"p_dataset_version_id": version_id, "p_error": None},
        )
        .execute()
    )
    if not response or response.data is not True:
        raise RuntimeError("Expired upload cleanup could not be completed")


@with_transient_retries
def cleanup_failed_run_output(item: dict) -> None:
    run_id = str(item["run_id"])
    dataset_paths = _validated_cleanup_paths(
        item.get("dataset_paths"), allow_empty=True
    )
    artifact_paths = _validated_cleanup_paths(item.get("artifact_paths"))
    errors = []
    for bucket, paths in (
        (BUCKET, dataset_paths),
        (ARTIFACT_BUCKET, artifact_paths),
    ):
        if not paths:
            continue
        try:
            get_client().storage.from_(bucket).remove(paths)
        except Exception as error:
            errors.append(error)
    if errors:
        get_client().rpc(
            "complete_run_output_cleanup",
            {"p_run_id": run_id, "p_error": "Storage object deletion failed."},
        ).execute()
        raise RuntimeError("Derived output objects could not be deleted") from errors[0]
    response = (
        get_client()
        .rpc(
            "complete_run_output_cleanup",
            {"p_run_id": run_id, "p_error": None},
        )
        .execute()
    )
    if not response or response.data is not True:
        raise RuntimeError("Run output cleanup could not be completed")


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
def mark_dataset_ingestion_failed(
    version_id: str,
    message: str,
    failure_code: str = "internal",
) -> None:
    get_client().rpc(
        "fail_dataset_ingestion",
        {
            "p_version_id": version_id,
            "p_error_message": message,
            "p_failure_code": failure_code,
        },
    ).execute()


@with_transient_retries
def mark_dataset_ingestion_cancelled(version_id: str, user_id: str) -> None:
    dataset = get_dataset(version_id, user_id, write=True)
    if dataset["status"] == "ready":
        raise ValueError("Dataset ingestion has already completed")
    if dataset.get("failure_category") == "cancelled":
        return
    response = (
        get_client()
        .rpc(
            "cancel_dataset_ingestion",
            {"p_version_id": version_id},
        )
        .execute()
    )
    if response and response.data is True:
        return
    current = get_dataset(version_id, user_id, write=True)
    if current.get("failure_category") != "cancelled":
        raise ValueError("Dataset ingestion has already completed")


def _get_dataset_with_workspace(
    version_id: str,
    user_id: str,
    *,
    write: bool = False,
) -> tuple[dict, str]:
    UUID(version_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("dataset_versions")
            .select(
                "*,datasets!inner(name,slug,project_id,projects!inner(workspace_id,archived_at)),"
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
    return dataset, str(workspace_id)


def get_dataset(version_id: str, user_id: str, *, write: bool = False) -> dict:
    return _get_dataset_with_workspace(version_id, user_id, write=write)[0]


def get_dataset_workspace_id(version_id: str, user_id: str) -> str:
    return _get_dataset_with_workspace(version_id, user_id)[1]


def get_remote_import_workspace_id(user_id: str, dataset_id: str | None) -> str:
    if dataset_id is None:
        project = get_active_project(user_id)
        if project.role not in {"owner", "editor"}:
            raise WorkspacePermissionError("Workspace write access is required")
        return project.workspace_id

    UUID(dataset_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("datasets")
            .select("id,projects!inner(workspace_id,archived_at)")
            .eq("id", dataset_id)
            .maybe_single()
            .execute()
        )
    )
    if response is None or response.data is None:
        raise DatasetNotFoundError("Dataset not found")
    project = response.data["projects"]
    if project["archived_at"] is not None:
        raise DatasetNotFoundError("Dataset not found")
    workspace_id = str(project["workspace_id"])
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
        raise DatasetNotFoundError("Dataset not found")
    if role not in {"owner", "editor"}:
        raise WorkspacePermissionError("Workspace write access is required")
    return workspace_id


@with_transient_retries
def delete_dataset(version_id: str, user_id: str) -> None:
    dataset = get_dataset(version_id, user_id, write=True)
    dataset_id = dataset["dataset_id"]
    versions_response = (
        get_client()
        .table("dataset_versions")
        .select("source_path,normalized_path")
        .eq("dataset_id", dataset_id)
        .execute()
    )
    paths = {
        path
        for version in (versions_response.data or [])
        for path in (version.get("source_path"), version.get("normalized_path"))
        if path
    }
    try:
        response = (
            get_client()
            .table("datasets")
            .delete()
            .eq("id", dataset_id)
            .eq("project_id", dataset["datasets"]["project_id"])
            .execute()
        )
    except APIError as error:
        if error.code == "23503":
            raise ValueError(
                "Delete dependent analyses, experiments, models, or derived datasets first."
            ) from error
        raise
    if response is None:
        raise RuntimeError("Dataset could not be deleted")
    if paths:
        get_client().storage.from_(BUCKET).remove(sorted(paths))


@with_transient_retries
def delete_analysis_workspace(version_id: str, user_id: str) -> None:
    dataset = get_dataset(version_id, user_id, write=True)
    project_id = dataset["datasets"]["project_id"]
    delete_agent_thread(version_id, user_id)
    get_client().table("analyses").delete().eq(
        "dataset_version_id", version_id
    ).eq("project_id", project_id).execute()
    get_client().table("analysis_plans").update({"supersedes_id": None}).eq(
        "dataset_version_id", version_id
    ).eq("project_id", project_id).execute()
    get_client().table("analysis_plans").delete().eq(
        "dataset_version_id", version_id
    ).eq("project_id", project_id).execute()


def list_dataset_versions(version_id: str, user_id: str) -> list[dict]:
    dataset = get_dataset(version_id, user_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("dataset_versions")
            .select(
                "id,version_number,status,row_count,column_count,completeness,"
                "duplicate_percentage,health_status,source_filename,source_format,"
                "size_bytes,created_by,parent_version_id,created_at"
            )
            .eq("dataset_id", dataset["dataset_id"])
            .execute()
        )
    )
    return sorted(response.data, key=lambda version: version["version_number"])


def compare_dataset_versions(
    version_id: str, other_version_id: str, user_id: str
) -> dict:
    current = get_dataset(version_id, user_id)
    other = get_dataset(other_version_id, user_id)
    if current["dataset_id"] != other["dataset_id"]:
        raise ValueError("Dataset versions must belong to the same dataset")

    current_columns = {column["name"]: column for column in current["dataset_columns"]}
    other_columns = {column["name"]: column for column in other["dataset_columns"]}
    shared = current_columns.keys() & other_columns.keys()
    return {
        "base_version": other["version_number"],
        "target_version": current["version_number"],
        "row_count_delta": current["row_count"] - other["row_count"],
        "completeness_delta": round(
            float(current["completeness"]) - float(other["completeness"]), 2
        ),
        "duplicate_percentage_delta": round(
            float(current["duplicate_percentage"])
            - float(other["duplicate_percentage"]),
            2,
        ),
        "added_columns": sorted(current_columns.keys() - other_columns.keys()),
        "removed_columns": sorted(other_columns.keys() - current_columns.keys()),
        "changed_columns": [
            {
                "name": name,
                "before_type": other_columns[name]["data_type"],
                "after_type": current_columns[name]["data_type"],
                "null_percentage_delta": round(
                    float(current_columns[name]["null_percentage"])
                    - float(other_columns[name]["null_percentage"]),
                    2,
                ),
            }
            for name in sorted(shared)
            if current_columns[name]["data_type"] != other_columns[name]["data_type"]
            or current_columns[name]["null_percentage"]
            != other_columns[name]["null_percentage"]
        ],
    }


@with_transient_retries
def create_analysis_plan(
    version_id: str,
    user_id: str,
    name: str,
    objective: str,
    steps: list[dict],
    expected_outputs: list[str],
    risk_level: str,
) -> dict:
    dataset = get_dataset(version_id, user_id, write=True)
    response = (
        get_client()
        .table("analysis_plans")
        .insert(
            {
                "project_id": dataset["datasets"]["project_id"],
                "dataset_version_id": version_id,
                "name": name,
                "objective": objective,
                "steps": steps,
                "expected_outputs": expected_outputs,
                "risk_level": risk_level,
                "created_by": user_id,
            }
        )
        .execute()
    )
    if not response.data:
        raise RuntimeError("Supabase did not return an analysis plan")
    return response.data[0]


def get_dataset_lineage(version_id: str, user_id: str) -> list[dict]:
    dataset = get_dataset(version_id, user_id)
    response = retry_transient(
        lambda: (
            get_client()
            .table("resource_lineage")
            .select(
                "upstream_type,upstream_id,downstream_type,downstream_id,"
                "relationship,metadata,created_at"
            )
            .eq("project_id", dataset["datasets"]["project_id"])
            .or_(f"upstream_id.eq.{version_id},downstream_id.eq.{version_id}")
            .execute()
        )
    )
    return response.data if response and response.data else []


def get_dataset_distributions(version_id: str, user_id: str) -> dict:
    dataset = get_dataset(version_id, user_id)
    path = dataset.get("distribution_path")
    if not path:
        return {"status": "unavailable", "columns": []}
    signed_url = get_client().storage.from_(BUCKET).create_signed_url(path, 60)
    if not signed_url or not signed_url.get("signedURL"):
        raise RuntimeError("Supabase did not return a download URL")
    with urlopen(signed_url["signedURL"], timeout=60) as response:
        raw = response.read(MAX_DISTRIBUTION_BYTES + 1)
    if len(raw) > MAX_DISTRIBUTION_BYTES:
        raise ValueError("Dataset distribution artifact is too large")
    payload = json.loads(raw)
    columns = payload.get("columns")
    if not isinstance(columns, list) or len(columns) > 100:
        raise ValueError("Dataset distribution artifact is invalid")
    if any(
        not isinstance(column, dict)
        or not isinstance(column.get("values"), list)
        or len(column["values"]) > 10
        for column in columns
    ):
        raise ValueError("Dataset distribution artifact is invalid")
    payload["status"] = dataset.get("distribution_status") or "complete"
    return payload


@with_transient_retries
def submit_run(
    user_id: str,
    project_id: str,
    command_type: str,
    payload: dict,
    idempotency_key: str,
) -> dict:
    try:
        rpc_name = (
            "submit_run"
            if command_type in {"analysis.sql", "dataset.transform"}
            else "submit_product_run"
        )
        response = (
            get_client()
            .rpc(
                rpc_name,
                {
                    "p_user_id": user_id,
                    "p_project_id": project_id,
                    "p_command_type": command_type,
                    "p_payload": payload,
                    "p_idempotency_key": idempotency_key,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError(
                "Workspace write access is required"
            ) from error
        if error.code == "P0001" and error.message in {
            "Compute selection exceeds the account plan",
            "Daily compute run limit reached",
            "Concurrent compute run limit reached",
            "Workspace usage budget exceeded",
        }:
            raise ExecutionLimitError(error.message) from error
        if error.code in {"22023", "23503", "23514"}:
            raise ValueError("Invalid run command") from error
        raise
    if response is None or not response.data:
        raise RuntimeError("Supabase did not return a run")
    return response.data


@with_transient_retries
def get_product_studio(user_id: str, project_id: str) -> dict:
    UUID(project_id)
    response = (
        get_client()
        .rpc(
            "get_product_studio",
            {"p_user_id": user_id, "p_project_id": project_id},
        )
        .execute()
    )
    if response is None or not response.data:
        raise ProjectNotFoundError("Project not found")
    return response.data


@with_transient_retries
def control_run(user_id: str, run_id: str, action: str, reason: str) -> dict:
    UUID(run_id)
    try:
        response = (
            get_client()
            .rpc(
                "control_run",
                {
                    "p_user_id": user_id,
                    "p_run_id": run_id,
                    "p_action": action,
                    "p_reason": reason,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError("Run is not available") from error
        if error.code in {"22023", "23514"}:
            raise ValueError("Run cannot be controlled") from error
        raise
    if response is None or not response.data:
        raise RuntimeError("Supabase did not return a run")
    return response.data


@with_transient_retries
def approve_run(user_id: str, run_id: str, reason: str) -> dict:
    UUID(run_id)
    try:
        response = (
            get_client()
            .rpc(
                "approve_run",
                {"p_user_id": user_id, "p_run_id": run_id, "p_reason": reason},
            )
            .execute()
        )
    except APIError as error:
        if error.code == "42501":
            raise WorkspacePermissionError("Run is not available") from error
        if error.code in {"22023", "23514"}:
            raise ValueError("Run cannot be approved") from error
        raise
    if response is None or not response.data:
        raise RuntimeError("Supabase did not return an approved run")
    return response.data


@with_transient_retries
def create_artifact_download(user_id: str, artifact_id: str) -> dict:
    UUID(artifact_id)
    artifact_response = (
        get_client()
        .rpc(
            "get_artifact_for_user",
            {"p_user_id": user_id, "p_artifact_id": artifact_id},
        )
        .execute()
    )
    if artifact_response is None or not artifact_response.data:
        raise DatasetNotFoundError("Artifact not found")
    artifact = artifact_response.data
    signed = (
        get_client()
        .storage.from_(ARTIFACT_BUCKET)
        .create_signed_url(artifact["storage_path"], 60)
    )
    if not signed or not signed.get("signedURL"):
        raise RuntimeError("Supabase did not return an artifact URL")
    return {**artifact, "download_url": signed["signedURL"], "expires_in": 60}


@with_transient_retries
def get_run_for_execution(run_id: str, user_id: str) -> dict:
    UUID(run_id)
    response = (
        get_client()
        .rpc(
            "get_run_for_execution",
            {"p_run_id": run_id, "p_user_id": user_id},
        )
        .execute()
    )
    if response is None or not response.data:
        raise DatasetNotFoundError("Run not found")
    return response.data


def get_run(run_id: str, user_id: str) -> dict:
    return get_run_for_execution(run_id, user_id)


@with_transient_retries
def mark_run_dispatched(run_id: str) -> None:
    get_client().rpc("mark_run_dispatched", {"p_run_id": run_id}).execute()


@with_transient_retries
def get_execution_policy(user_id: str) -> dict:
    response = (
        get_client().rpc("get_execution_policy", {"p_user_id": user_id}).execute()
    )
    if response is None or not response.data:
        raise RuntimeError("Supabase did not return an execution policy")
    return response.data


@with_transient_retries
def mark_run_external_execution(run_id: str, execution_id: str, kind: str) -> None:
    response = (
        get_client()
        .rpc(
            "mark_run_external_execution",
            {
                "p_run_id": run_id,
                "p_execution_id": execution_id,
                "p_execution_kind": kind,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Run is no longer executing")


@with_transient_retries
def prepare_remote_execution(
    completion_token: str,
    execution_kind: str,
    timeout_seconds: int,
    *,
    run_id: str | None = None,
    dataset_version_id: str | None = None,
) -> None:
    response = (
        get_client()
        .rpc(
            "prepare_remote_execution",
            {
                "p_completion_token": completion_token,
                "p_execution_kind": execution_kind,
                "p_timeout_seconds": timeout_seconds,
                "p_run_id": run_id,
                "p_dataset_version_id": dataset_version_id,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Remote execution target is no longer active")


@with_transient_retries
def register_remote_execution(completion_token: str, execution_id: str) -> None:
    response = (
        get_client()
        .rpc(
            "register_remote_execution",
            {
                "p_completion_token": completion_token,
                "p_external_execution_id": execution_id,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Remote execution could not be registered")


@with_transient_retries
def claim_remote_dispatch(completion_token: str) -> bool:
    response = (
        get_client()
        .rpc("claim_remote_dispatch", {"p_completion_token": completion_token})
        .execute()
    )
    return bool(response and response.data is True)


@with_transient_retries
def register_remote_child_execution(
    completion_token: str, execution_id: str
) -> None:
    response = (
        get_client()
        .rpc(
            "register_remote_child_execution",
            {
                "p_completion_token": completion_token,
                "p_child_execution_id": execution_id,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Remote child execution could not be registered")


@with_transient_retries
def consume_remote_execution(completion_token: str) -> bool:
    response = (
        get_client()
        .rpc("consume_remote_execution", {"p_completion_token": completion_token})
        .execute()
    )
    return bool(response and response.data is True)


@with_transient_retries
def expire_remote_execution(completion_token: str) -> dict | None:
    response = (
        get_client()
        .rpc("expire_remote_execution", {"p_completion_token": completion_token})
        .execute()
    )
    return response.data if response and isinstance(response.data, dict) else None


def _require_remote_execution_list(response: object, operation: str) -> list[dict]:
    data = getattr(response, "data", None)
    if not isinstance(data, list):
        raise RuntimeError(f"{operation} returned an invalid response")
    return data


@with_transient_retries
def list_remote_completion_outbox(limit: int = 100) -> list[dict]:
    response = (
        get_client()
        .rpc("list_remote_completion_outbox", {"p_limit": limit})
        .execute()
    )
    return _require_remote_execution_list(response, "list_remote_completion_outbox")


@with_transient_retries
def list_expired_remote_executions(limit: int = 100) -> list[dict]:
    response = (
        get_client()
        .rpc("list_expired_remote_executions", {"p_limit": limit})
        .execute()
    )
    return _require_remote_execution_list(response, "list_expired_remote_executions")


@with_transient_retries
def list_pending_remote_cancellations(limit: int = 100) -> list[dict]:
    response = (
        get_client()
        .rpc("list_pending_remote_cancellations", {"p_limit": limit})
        .execute()
    )
    return _require_remote_execution_list(
        response, "list_pending_remote_cancellations"
    )


@with_transient_retries
def acknowledge_remote_cancellation(completion_token: str) -> bool:
    response = (
        get_client()
        .rpc(
            "acknowledge_remote_cancellation",
            {"p_completion_token": completion_token},
        )
        .execute()
    )
    return bool(response and response.data is True)


@with_transient_retries
def cancel_persisted_remote_execution(
    *, run_id: str | None = None, dataset_version_id: str | None = None
) -> dict | None:
    response = (
        get_client()
        .rpc(
            "cancel_persisted_remote_execution",
            {"p_run_id": run_id, "p_dataset_version_id": dataset_version_id},
        )
        .execute()
    )
    return response.data if response and isinstance(response.data, dict) else None


@with_transient_retries
def reserve_agent_usage(user_id: str, project_id: str, dataset_version_id: str) -> dict:
    try:
        response = (
            get_client()
            .rpc(
                "reserve_agent_usage",
                {
                    "p_user_id": user_id,
                    "p_project_id": project_id,
                    "p_dataset_version_id": dataset_version_id,
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "P0001":
            raise ExecutionLimitError(error.message) from error
        raise
    if response is None or not response.data:
        raise RuntimeError("Supabase did not reserve agent usage")
    return response.data


@with_transient_retries
def settle_agent_usage(
    reservation_id: str,
    status: str,
    input_tokens: int,
    output_tokens: int,
    runtime_ms: int,
) -> None:
    get_client().rpc(
        "settle_agent_usage",
        {
            "p_id": reservation_id,
            "p_status": status,
            "p_input_tokens": input_tokens,
            "p_output_tokens": output_tokens,
            "p_runtime_ms": runtime_ms,
        },
    ).execute()


@with_transient_retries
def list_pending_run_dispatches(limit: int = 100) -> list[dict]:
    response = (
        get_client()
        .table("runs")
        .select("id,actor_id,project_id")
        .eq("status", "queued")
        .is_("dispatched_at", "null")
        .order("created_at")
        .limit(limit)
        .execute()
    )
    return response.data if response and response.data else []


@with_transient_retries
def start_run(run_id: str) -> None:
    response = get_client().rpc("start_run", {"p_run_id": run_id}).execute()
    if response is None or response.data is not True:
        raise ValueError("Run is not queued")


@with_transient_retries
def complete_product_run(run_id: str, result: dict) -> None:
    response = (
        get_client()
        .rpc(
            "complete_product_run_v2",
            {"p_run_id": run_id, "p_result": result},
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Product run could not be completed")


@with_transient_retries
def record_run_compute_usage(run_id: str, runtime_ms: int) -> dict:
    response = (
        get_client()
        .rpc(
            "record_run_compute_usage",
            {"p_run_id": run_id, "p_runtime_ms": runtime_ms},
        )
        .execute()
    )
    if response is None or not isinstance(response.data, dict):
        raise ValueError("Run compute usage could not be recorded")
    return response.data


@with_transient_retries
def complete_analysis_run(
    run_id: str,
    columns: list[str],
    rows: list[list],
    truncated: bool = False,
) -> None:
    response = (
        get_client()
        .rpc(
            "complete_analysis_run",
            {
                "p_run_id": run_id,
                "p_columns": columns,
                "p_rows": rows,
                "p_truncated": truncated,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Analysis run could not be completed")


@with_transient_retries
def prepare_transform_run(run_id: str) -> dict:
    response = get_client().rpc("prepare_transform_run", {"p_run_id": run_id}).execute()
    if response is None or not response.data:
        raise ValueError("Dataset transformation could not be prepared")
    return response.data


@with_transient_retries
def complete_transform_run(run_id: str) -> None:
    response = (
        get_client().rpc("complete_transform_run", {"p_run_id": run_id}).execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Dataset transformation could not be completed")


@with_transient_retries
def finalize_transform_run(run_id: str, profile: dict, preview: list[dict]) -> None:
    response = (
        get_client()
        .rpc(
            "finalize_transform_run",
            {"p_run_id": run_id, "p_profile": profile, "p_preview": preview},
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise ValueError("Dataset transformation could not be finalized")


@with_transient_retries
def fail_run(run_id: str, category: str, message: str) -> None:
    get_client().rpc(
        "fail_run",
        {
            "p_run_id": run_id,
            "p_failure_category": category,
            "p_error_message": message,
        },
    ).execute()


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


def get_normalized_signed_url(
    version_id: str, user_id: str, expires_in: int = 60
) -> str:
    dataset = get_dataset(version_id, user_id)
    if dataset["status"] != "ready":
        raise ValueError("Dataset ingestion is not complete")
    if not 1 <= expires_in <= 900:
        raise ValueError("Signed URL lifetime is invalid")
    signed = (
        get_client()
        .storage.from_(BUCKET)
        .create_signed_url(dataset["normalized_path"], expires_in)
    )
    if not signed or not signed.get("signedURL"):
        raise RuntimeError("Supabase did not return a download URL")
    return signed["signedURL"]
