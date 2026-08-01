from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import UUID

import inngest.fast_api
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from postgrest.exceptions import APIError
from starlette.concurrency import run_in_threadpool

from kusama.agent import stream_dataset_chat
from kusama.auth import authenticated_user_id
from kusama.commands import RunSubmission, submit_command
from kusama.datasets import (
    DatasetQueryError,
    DatasetRemoteAccessError,
    DatasetRows,
    QueryResult,
    browse_dataset,
    query_dataset,
)
from kusama.email_verification import router as email_verification_router
from kusama.operations import initialize_observability, router as operations_router
from kusama.product_execution import cancel_remote_execution
from kusama.remote_import import RemoteImportError, upload_remote_dataset
from kusama.run_logs import read_run_logs
from kusama.store import (
    DatasetNotFoundError,
    ExecutionLimitError,
    PlanLimitError,
    ProjectNotFoundError,
    WorkspacePermissionError,
    WorkspaceNotFoundError,
    WorkspaceDeletionError,
    activate_project,
    approve_run,
    archive_project,
    create_project,
    create_workspace,
    create_artifact_download,
    cancel_dataset_upload,
    compare_dataset_versions,
    create_dataset_upload_intent,
    delete_workspace,
    delete_analysis_workspace,
    delete_agent_thread,
    delete_dataset,
    download_normalized,
    get_agent_chat,
    get_dataset,
    get_dataset_workspace_id,
    get_dataset_distributions,
    get_dataset_lineage,
    get_execution_policy,
    get_normalized_signed_url,
    get_project_catalog,
    get_product_studio,
    get_remote_import_workspace_id,
    get_run,
    get_client,
    list_dataset_versions,
    finalize_dataset_upload,
    mark_dataset_dispatched,
    mark_dataset_failed,
    mark_dataset_ingestion_cancelled,
    mark_run_dispatched,
    rename_project,
    reserve_expensive_api_operation,
    control_run,
)
from kusama.workflows import (
    enqueue_dataset,
    enqueue_dataset_cancellation,
    enqueue_run,
    enqueue_run_cancellation,
    functions,
    inngest_client,
)

MAX_UPLOAD_BYTES = int(os.environ.get("KUSAMA_MAX_UPLOAD_BYTES", "50000000"))
MAX_API_BODY_BYTES = int(os.environ.get("KUSAMA_MAX_API_BODY_BYTES", "1048576"))
MAX_API_BODY_TIMEOUT_SECONDS = min(
    60, max(1, int(os.environ.get("KUSAMA_API_BODY_TIMEOUT_SECONDS", "30")))
)
MAX_INFERENCE_WAIT_SECONDS = min(
    450, max(30, int(os.environ.get("KUSAMA_INFERENCE_WAIT_SECONDS", "360")))
)
DATASET_REQUEST_ERROR = "Dataset could not be created."
DATASET_INGESTION_ERROR = "Dataset ingestion could not be queued."
logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Kusama API", version="0.1.0")
initialize_observability()
app.include_router(email_verification_router)
app.include_router(operations_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("WEB_URL", "http://localhost:3000")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)


class DatasetCreated(BaseModel):
    version_id: str
    status: str


class DatasetUploadIntentRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    name: str | None = Field(default=None, max_length=100)
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)
    idempotency_key: str = Field(min_length=16, max_length=128)
    dataset_id: UUID | None = None


class DatasetUploadIntent(BaseModel):
    version_id: str
    bucket: str
    upload_path: str
    status: str


class RemoteDatasetImportRequest(BaseModel):
    url: str = Field(min_length=8, max_length=4000)
    name: str | None = Field(default=None, max_length=100)
    idempotency_key: str = Field(min_length=16, max_length=128)
    dataset_id: UUID | None = None


class DatasetQuery(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)


class AgentPrompt(BaseModel):
    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def message_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be blank")
        return value


class WorkspaceCreate(BaseModel):
    workspace_name: str = Field(min_length=1, max_length=100)
    project_name: str = Field(min_length=1, max_length=100)


class ProjectCreate(BaseModel):
    workspace_id: str
    name: str = Field(min_length=1, max_length=100)


class ProjectRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ProjectCreated(BaseModel):
    project_id: str


class RunControlRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def _upload_remote_with_reservation(
    user_id: str,
    request: RemoteDatasetImportRequest,
):
    dataset_id = str(request.dataset_id) if request.dataset_id else None
    workspace_id = get_remote_import_workspace_id(user_id, dataset_id)
    with reserve_expensive_api_operation(
        user_id, workspace_id, "dataset.remote_import"
    ):
        return upload_remote_dataset(
            request.url.strip(),
            request.name,
            user_id,
            request.idempotency_key,
            dataset_id,
            MAX_UPLOAD_BYTES,
        )


async def _read_limited_json(request: Request) -> object:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_API_BODY_BYTES:
                raise HTTPException(413, "Request body is too large")
        except ValueError as error:
            raise HTTPException(400, "Invalid Content-Length header") from error
    body = bytearray()
    try:
        async with asyncio.timeout(MAX_API_BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > MAX_API_BODY_BYTES:
                    raise HTTPException(413, "Request body is too large")
    except TimeoutError as error:
        raise HTTPException(408, "Request body took too long to upload") from error
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HTTPException(400, "Request body must be valid JSON") from error


def _prediction_rows(value: object) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 1000:
        raise HTTPException(400, "Prediction payload must contain 1 to 1000 rows")
    for row in value:
        if not isinstance(row, dict) or len(row) > 100:
            raise HTTPException(400, "Every prediction row must be a bounded object")
        for key, item in row.items():
            if not isinstance(key, str) or len(key) > 255:
                raise HTTPException(400, "Prediction field names are invalid")
            if (
                isinstance(item, (dict, list))
                or (isinstance(item, str) and len(item) > 4000)
                or (isinstance(item, float) and not math.isfinite(item))
            ):
                raise HTTPException(
                    400, "Nested or oversized prediction values are not supported"
                )
    return value


def _record_prediction_usage(
    event_id: int,
    status_value: str,
    latency_ms: int,
    schema_valid: bool,
    aggregate: dict,
) -> None:
    response = (
        get_client()
        .rpc(
            "record_prediction_event_usage",
            {
                "p_event_id": event_id,
                "p_status": status_value,
                "p_latency_ms": max(0, latency_ms),
                "p_schema_valid": schema_valid,
                "p_aggregate": aggregate,
            },
        )
        .execute()
    )
    if not response or response.data is not True:
        raise RuntimeError("Prediction usage could not be recorded")


def _reserve_prediction_request(raw_key: str, deployment_id: str) -> tuple[int, dict]:
    key_response = (
        get_client()
        .table("prediction_api_keys")
        .select("id,expires_at")
        .eq("key_hash", sha256(raw_key.encode()).hexdigest())
        .eq("deployment_id", deployment_id)
        .is_("revoked_at", "null")
        .maybe_single()
        .execute()
    )
    if not key_response or not key_response.data:
        raise HTTPException(401, "Invalid prediction credential")
    expires_at = key_response.data.get("expires_at")
    if expires_at and datetime.fromisoformat(
        expires_at.replace("Z", "+00:00")
    ) <= datetime.now(timezone.utc):
        raise HTTPException(401, "Prediction credential expired")

    try:
        reservation = (
            get_client()
            .rpc(
                "reserve_prediction_request",
                {"p_key_id": key_response.data["id"]},
            )
            .execute()
        )
    except APIError as error:
        if error.code == "P0001":
            raise HTTPException(429, "Prediction quota exceeded") from error
        if error.code == "22023":
            raise HTTPException(409, str(error)) from error
        if error.code == "42501":
            raise HTTPException(401, "Prediction credential is unavailable") from error
        raise
    reserved = reservation.data if reservation else None
    event_id = reserved.get("event_id") if isinstance(reserved, dict) else None
    if not isinstance(event_id, int):
        raise HTTPException(503, "Prediction capacity could not be reserved")
    storage_path = reserved.get("storage_path")
    input_schema = reserved.get("input_schema")
    model_version_id = reserved.get("model_version_id")
    try:
        if (
            not isinstance(storage_path, str)
            or not isinstance(input_schema, dict)
            or not isinstance(model_version_id, str)
        ):
            raise RuntimeError("Prediction deployment context is incomplete")
        signed = get_client().storage.from_("artifacts").create_signed_url(
            storage_path, 900
        )
        model_url = signed.get("signedURL") if isinstance(signed, dict) else None
        if not isinstance(model_url, str):
            raise RuntimeError("Prediction model URL is unavailable")
    except Exception as error:
        _record_prediction_usage(
            event_id,
            "failed",
            0,
            False,
            {"row_count": 0, "error": "model_prepare_failed"},
        )
        raise HTTPException(503, "Prediction model could not be prepared") from error
    return event_id, {
        "model_version_id": model_version_id,
        "model_url": model_url,
        "input_schema": input_schema,
        "model_name": reserved.get("model_name"),
    }


def _claim_prediction_request(event_id: int) -> None:
    response = (
        get_client()
        .rpc("claim_prediction_request", {"p_event_id": event_id})
        .execute()
    )
    if not response or response.data is not True:
        raise HTTPException(409, "Prediction reservation expired")


@app.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def submit_user_run(
    submission: RunSubmission,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        run = await run_in_threadpool(submit_command, submission, user_id)
        if run.get("status") == "queued" and not run.get("dispatched_at"):
            await enqueue_run(str(run["id"]), user_id, submission.project_id)
            await run_in_threadpool(mark_run_dispatched, str(run["id"]))
        return run
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ExecutionLimitError as error:
        raise HTTPException(429, str(error)) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        logger.error("Run submission failed: %s", error, exc_info=True)
        raise HTTPException(503, "Run could not be submitted.") from error


@app.get("/runs/{run_id}")
def read_run(
    run_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        UUID(run_id)
        return get_run(run_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Run not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid run ID") from error


@app.get("/runs/{run_id}/logs")
def read_user_run_logs(
    run_id: str,
    after: str = "-",
    limit: int = 200,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        get_run(run_id, user_id)
        return {"events": read_run_logs(run_id, after, limit)}
    except (DatasetNotFoundError, ValueError) as error:
        raise HTTPException(404, "Run not found") from error


@app.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_user_run(
    run_id: str,
    request: RunControlRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        run = await run_in_threadpool(
            control_run, user_id, run_id, "cancel", request.reason
        )
        try:
            await run_in_threadpool(cancel_remote_execution, run)
        except Exception:
            logger.exception(
                "Immediate remote cancellation failed for run %s; "
                "durable cancellation will retry",
                run_id,
            )
        await enqueue_run_cancellation(run_id, user_id)
        return run
    except WorkspacePermissionError as error:
        raise HTTPException(404, "Run not found") from error
    except ValueError as error:
        raise HTTPException(409, "Run cannot be cancelled") from error


@app.post("/runs/{run_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def approve_user_run(
    run_id: str,
    request: RunControlRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        run = await run_in_threadpool(approve_run, user_id, run_id, request.reason)
        await enqueue_run(str(run["id"]), user_id, str(run["project_id"]))
        await run_in_threadpool(mark_run_dispatched, str(run["id"]))
        return run
    except WorkspacePermissionError as error:
        raise HTTPException(404, "Run not found") from error
    except ValueError as error:
        raise HTTPException(409, "Run cannot be approved") from error


@app.post("/runs/{run_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_user_run(
    run_id: str,
    request: RunControlRequest,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        run = await run_in_threadpool(
            control_run, user_id, run_id, "retry", request.reason
        )
        await enqueue_run(str(run["id"]), user_id, str(run["project_id"]))
        await run_in_threadpool(mark_run_dispatched, str(run["id"]))
        return run
    except WorkspacePermissionError as error:
        raise HTTPException(404, "Run not found") from error
    except ValueError as error:
        raise HTTPException(409, "Run cannot be retried") from error


@app.get("/projects/{project_id}/studio")
def read_product_studio(
    project_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        return get_product_studio(user_id, project_id)
    except (ProjectNotFoundError, ValueError) as error:
        raise HTTPException(404, "Project not found") from error


@app.get("/artifacts/{artifact_id}/download")
def download_artifact(
    artifact_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        return create_artifact_download(user_id, artifact_id)
    except (DatasetNotFoundError, ValueError) as error:
        raise HTTPException(404, "Artifact not found") from error


def _project_http_error(error: Exception) -> HTTPException:
    if isinstance(error, WorkspaceNotFoundError):
        return HTTPException(404, "Workspace not found")
    if isinstance(error, ProjectNotFoundError):
        return HTTPException(404, "Project not found")
    if isinstance(error, WorkspacePermissionError):
        return HTTPException(403, "Workspace write access is required")
    if isinstance(error, PlanLimitError):
        return HTTPException(409, str(error))
    if isinstance(error, ValueError):
        return HTTPException(400, "Invalid project request")
    raise error


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "revision": os.environ.get(
            "KUSAMA_GIT_SHA", os.environ.get("VERCEL_GIT_COMMIT_SHA", "unknown")
        ),
    }


@app.post("/inference/predict/{deployment_id}")
async def predict_online(
    deployment_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict:
    """Authenticate and bound public prediction requests before starting Modal."""
    started = perf_counter()
    scheme, _, raw_key = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not raw_key:
        raise HTTPException(401, "A valid prediction credential is required")
    event_id, inference_context = await run_in_threadpool(
        _reserve_prediction_request, raw_key, deployment_id
    )

    rows: list[dict] | None = None
    call = None
    usage_recorded = False
    try:
        rows = _prediction_rows(await _read_limited_json(request))
        import modal

        function = modal.Function.from_name(
            os.environ.get("KUSAMA_PRODUCT_MODAL_APP_NAME", "kusama-product"),
            "run_online_inference",
            environment_name=os.environ.get("MODAL_ENVIRONMENT") or None,
        )
        await run_in_threadpool(_claim_prediction_request, event_id)
        try:
            async with asyncio.timeout(MAX_INFERENCE_WAIT_SECONDS):
                call = await function.spawn.aio(
                    {
                        "deployment_id": deployment_id,
                        "rows": rows,
                        **inference_context,
                    }
                )
                result = await call.get.aio(timeout=MAX_INFERENCE_WAIT_SECONDS)
        except TimeoutError as error:
            if call is not None:
                try:
                    await asyncio.wait_for(
                        call.cancel.aio(terminate_containers=True), timeout=10
                    )
                except Exception:
                    logger.exception("Unable to cancel timed-out prediction %s", event_id)
            raise RuntimeError("Prediction worker timed out") from error
        if not isinstance(result, dict):
            raise RuntimeError("Prediction worker returned an invalid response")
        aggregate = result.pop("aggregate", {"row_count": len(rows)})
        invalid_input = result.pop("invalid_input", False)
        if invalid_input is not False:
            await run_in_threadpool(
                _record_prediction_usage,
                event_id,
                "failed",
                int(result.get("latency_ms", 0)),
                False,
                aggregate,
            )
            usage_recorded = True
            raise HTTPException(422, "Prediction input is incompatible with the model")
        await run_in_threadpool(
            _record_prediction_usage,
            event_id,
            "succeeded",
            int(result.get("latency_ms", 0)),
            True,
            aggregate,
        )
        usage_recorded = True
        return result
    except asyncio.CancelledError:
        if call is not None:
            try:
                await asyncio.shield(
                    asyncio.wait_for(
                        call.cancel.aio(terminate_containers=True), timeout=10
                    )
                )
            except Exception:
                logger.exception("Unable to cancel prediction call %s", event_id)
        try:
            await asyncio.shield(
                run_in_threadpool(
                    _record_prediction_usage,
                    event_id,
                    "failed",
                    int((perf_counter() - started) * 1000),
                    False,
                    {"row_count": len(rows or []), "error": "request_cancelled"},
                )
            )
        except Exception:
            logger.exception("Unable to record cancelled prediction event %s", event_id)
        raise
    except HTTPException:
        try:
            if not usage_recorded:
                await run_in_threadpool(
                    _record_prediction_usage,
                    event_id,
                    "failed",
                    int((perf_counter() - started) * 1000),
                    False,
                    {"row_count": len(rows or []), "error": "invalid_input"},
                )
        except Exception:
            logger.exception("Unable to record invalid prediction event %s", event_id)
        raise
    except Exception as error:
        try:
            await run_in_threadpool(
                _record_prediction_usage,
                event_id,
                "failed",
                int((perf_counter() - started) * 1000),
                False,
                {"row_count": len(rows or []), "error": "inference_failed"},
            )
        except Exception:
            logger.exception("Unable to record failed prediction event %s", event_id)
        logger.error("Online prediction failed: %s", error, exc_info=True)
        raise HTTPException(503, "Prediction could not be completed") from error


@app.get("/execution-policy")
def read_execution_policy(
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    return get_execution_policy(user_id)


@app.get("/project-context")
def read_project_context(
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    return get_project_catalog(user_id)


@app.post("/workspaces", response_model=ProjectCreated)
def create_user_workspace(
    request: WorkspaceCreate,
    user_id: str = Depends(authenticated_user_id),
) -> ProjectCreated:
    try:
        project_id = create_workspace(
            user_id, request.workspace_name.strip(), request.project_name.strip()
        )
    except (
        PlanLimitError,
        ProjectNotFoundError,
        WorkspacePermissionError,
        ValueError,
    ) as error:
        raise _project_http_error(error) from error
    return ProjectCreated(project_id=project_id)


@app.post("/projects", response_model=ProjectCreated)
def create_user_project(
    request: ProjectCreate,
    user_id: str = Depends(authenticated_user_id),
) -> ProjectCreated:
    try:
        project_id = create_project(user_id, request.workspace_id, request.name.strip())
    except (
        ProjectNotFoundError,
        PlanLimitError,
        WorkspaceNotFoundError,
        WorkspacePermissionError,
        ValueError,
    ) as error:
        raise _project_http_error(error) from error
    return ProjectCreated(project_id=project_id)


@app.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user_workspace(
    workspace_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        delete_workspace(workspace_id, user_id)
    except (WorkspaceNotFoundError, WorkspacePermissionError, ValueError) as error:
        raise _project_http_error(error) from error
    except WorkspaceDeletionError as error:
        raise HTTPException(503, str(error)) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/projects/{project_id}/activate", status_code=status.HTTP_204_NO_CONTENT)
def activate_user_project(
    project_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        activate_project(user_id, project_id)
    except (ProjectNotFoundError, WorkspacePermissionError, ValueError) as error:
        raise _project_http_error(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.patch("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def rename_user_project(
    project_id: str,
    request: ProjectRename,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        rename_project(user_id, project_id, request.name.strip())
    except (ProjectNotFoundError, WorkspacePermissionError, ValueError) as error:
        raise _project_http_error(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/projects/{project_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_user_project(
    project_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        archive_project(user_id, project_id)
    except (ProjectNotFoundError, WorkspacePermissionError, ValueError) as error:
        raise _project_http_error(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post(
    "/datasets/upload-intents", response_model=DatasetUploadIntent, status_code=201
)
def create_dataset_upload_intent_route(
    request: DatasetUploadIntentRequest,
    user_id: str = Depends(authenticated_user_id),
) -> DatasetUploadIntent:
    filename = Path(request.filename).name
    extension = Path(filename).suffix.lower()
    if extension not in {".csv", ".parquet"}:
        raise HTTPException(400, "Only CSV and Parquet files are supported")
    try:
        intent = create_dataset_upload_intent(
            (request.name or Path(filename).stem).strip() or "Dataset",
            filename,
            request.size_bytes,
            user_id,
            request.idempotency_key,
            str(request.dataset_id) if request.dataset_id else None,
        )
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(400, DATASET_REQUEST_ERROR) from error
    return DatasetUploadIntent(
        version_id=intent.version_id,
        bucket="datasets",
        upload_path=intent.upload_path,
        status=intent.status,
    )


@app.get("/datasets/upload-limits")
def dataset_upload_limits(user_id: str = Depends(authenticated_user_id)) -> dict:
    return {"max_bytes": MAX_UPLOAD_BYTES}


@app.post(
    "/datasets/{version_id}/complete",
    response_model=DatasetCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
async def complete_dataset_upload(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> DatasetCreated:
    try:
        dispatch_required = await run_in_threadpool(
            finalize_dataset_upload, version_id, user_id
        )
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        await _mark_failed_dataset(version_id, error, DATASET_REQUEST_ERROR)
        raise HTTPException(400, DATASET_REQUEST_ERROR) from error
    except Exception as error:
        await _mark_failed_dataset(version_id, error, DATASET_INGESTION_ERROR)
        raise HTTPException(503, DATASET_INGESTION_ERROR) from error
    if dispatch_required:
        try:
            await enqueue_dataset(version_id, user_id)
            await run_in_threadpool(mark_dataset_dispatched, version_id)
        except Exception as error:
            logger.error(
                "Dataset ingestion dispatch failed for version %s: %s",
                version_id,
                error,
                exc_info=(type(error), error, error.__traceback__),
            )
            raise HTTPException(503, DATASET_INGESTION_ERROR) from error
    return DatasetCreated(version_id=version_id, status="processing")


@app.post(
    "/datasets/remote-imports",
    response_model=DatasetCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
async def import_remote_dataset_route(
    request: RemoteDatasetImportRequest,
    user_id: str = Depends(authenticated_user_id),
) -> DatasetCreated:
    try:
        intent = await run_in_threadpool(
            _upload_remote_with_reservation, user_id, request
        )
        dispatch_required = await run_in_threadpool(
            finalize_dataset_upload, intent.version_id, user_id
        )
    except RemoteImportError as error:
        raise HTTPException(400, str(error)) from error
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ExecutionLimitError as error:
        raise HTTPException(429, str(error)) from error
    except ValueError as error:
        raise HTTPException(400, DATASET_REQUEST_ERROR) from error
    except Exception as error:
        logger.error("Remote dataset import failed: %s", error, exc_info=True)
        raise HTTPException(503, DATASET_INGESTION_ERROR) from error
    if dispatch_required:
        try:
            await enqueue_dataset(intent.version_id, user_id)
            await run_in_threadpool(mark_dataset_dispatched, intent.version_id)
        except Exception as error:
            logger.error("Remote dataset dispatch failed: %s", error, exc_info=True)
            raise HTTPException(503, DATASET_INGESTION_ERROR) from error
    return DatasetCreated(version_id=intent.version_id, status="processing")


@app.delete("/datasets/{version_id}/upload", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_dataset_upload_route(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        cancelled = await run_in_threadpool(cancel_dataset_upload, version_id, user_id)
        if not cancelled:
            await run_in_threadpool(
                mark_dataset_ingestion_cancelled,
                version_id,
                user_id,
            )
            await enqueue_dataset_cancellation(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _mark_failed_dataset(
    version_id: str | None,
    error: Exception,
    public_message: str,
) -> None:
    logger.error(
        "Dataset ingestion failed for version %s: %s",
        version_id,
        error,
        exc_info=(type(error), error, error.__traceback__),
    )
    if version_id is None:
        return
    try:
        await run_in_threadpool(mark_dataset_failed, version_id, public_message)
    except Exception:
        logger.exception("Failed to mark dataset version %s as failed", version_id)


@app.get("/datasets/{version_id}")
def read_dataset(
    version_id: str, user_id: str = Depends(authenticated_user_id)
) -> dict:
    try:
        return get_dataset(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.get("/datasets/{version_id}/versions")
def read_dataset_versions(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> list[dict]:
    try:
        return list_dataset_versions(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.get("/datasets/{version_id}/compare/{other_version_id}")
def compare_dataset_version_route(
    version_id: str,
    other_version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        return compare_dataset_versions(version_id, other_version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.get("/datasets/{version_id}/lineage")
def read_dataset_lineage(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> list[dict]:
    try:
        return get_dataset_lineage(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.get("/datasets/{version_id}/distributions")
def read_dataset_distributions(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        return get_dataset_distributions(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.post("/datasets/{version_id}/query", response_model=QueryResult)
def run_query(
    version_id: str,
    request: DatasetQuery,
    user_id: str = Depends(authenticated_user_id),
) -> QueryResult:
    try:
        workspace_id = get_dataset_workspace_id(version_id, user_id)
        with reserve_expensive_api_operation(user_id, workspace_id, "dataset.query"):
            with download_normalized(version_id, user_id) as normalized:
                return query_dataset(Path(normalized.name), request.sql)
    except ExecutionLimitError as error:
        raise HTTPException(429, str(error)) from error
    except DatasetQueryError as error:
        raise HTTPException(400, str(error)) from error
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.get("/datasets/{version_id}/rows", response_model=DatasetRows)
def read_dataset_rows(
    version_id: str,
    offset: int = 0,
    limit: int = 100,
    sort_by: str | None = None,
    sort_order: str = "asc",
    filter_column: str | None = None,
    filter_value: str | None = None,
    user_id: str = Depends(authenticated_user_id),
) -> DatasetRows:
    try:
        workspace_id = get_dataset_workspace_id(version_id, user_id)
        with reserve_expensive_api_operation(user_id, workspace_id, "dataset.rows"):
            dataset = get_dataset(version_id, user_id)
            if dataset["status"] != "ready":
                raise HTTPException(409, "Dataset ingestion is not complete")
            columns = [column["name"] for column in dataset["dataset_columns"]]
            controls = {
                "offset": offset,
                "limit": limit,
                "sort_by": sort_by,
                "sort_order": sort_order,
                "filter_column": filter_column,
                "filter_value": filter_value,
            }
            try:
                return browse_dataset(
                    get_normalized_signed_url(version_id, user_id), columns, **controls
                )
            except DatasetRemoteAccessError:
                with download_normalized(version_id, user_id) as normalized:
                    return browse_dataset(Path(normalized.name), columns, **controls)
    except ExecutionLimitError as error:
        raise HTTPException(429, str(error)) from error
    except DatasetQueryError as error:
        raise HTTPException(400, str(error)) from error
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.get("/datasets/{version_id}/chat")
def read_agent_chat(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> dict:
    try:
        return get_agent_chat(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error


@app.delete("/analysis/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_analysis_workspace_route(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        delete_analysis_workspace(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Analysis not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.delete("/datasets/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset_route(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        delete_dataset(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/datasets/{version_id}/chat")
def create_agent_message(
    version_id: str,
    prompt: AgentPrompt,
    user_id: str = Depends(authenticated_user_id),
) -> StreamingResponse:
    try:
        dataset = get_dataset(version_id, user_id, write=True)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error
    if dataset["status"] != "ready":
        raise HTTPException(409, "Dataset ingestion is not complete")

    async def stream():
        try:
            async for event in stream_dataset_chat(
                version_id,
                user_id,
                str(dataset["datasets"]["project_id"]),
                prompt.message,
            ):
                yield json.dumps(event) + "\n"
        except ExecutionLimitError as error:
            yield json.dumps({"type": "error", "message": str(error)}) + "\n"
        except Exception:
            logger.exception("Agent chat stream failed for dataset %s", version_id)
            yield (
                json.dumps(
                    {
                        "type": "error",
                        "message": "The agent could not complete this analysis.",
                    }
                )
                + "\n"
            )

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.delete("/datasets/{version_id}/chat", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent_chat(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        delete_agent_thread(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
    except ValueError as error:
        raise HTTPException(400, "Invalid dataset version ID") from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


inngest.fast_api.serve(app, inngest_client, functions)
