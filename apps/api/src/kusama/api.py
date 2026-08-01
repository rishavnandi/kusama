from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from uuid import UUID

import inngest.fast_api
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator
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
    get_dataset_distributions,
    get_dataset_lineage,
    get_execution_policy,
    get_normalized_signed_url,
    get_project_catalog,
    get_product_studio,
    get_run,
    list_dataset_versions,
    finalize_dataset_upload,
    mark_dataset_dispatched,
    mark_dataset_failed,
    mark_dataset_ingestion_cancelled,
    mark_run_dispatched,
    rename_project,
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
    sql: str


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
            upload_remote_dataset,
            request.url.strip(),
            request.name,
            user_id,
            request.idempotency_key,
            str(request.dataset_id) if request.dataset_id else None,
            MAX_UPLOAD_BYTES,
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
        with download_normalized(version_id, user_id) as normalized:
            return query_dataset(Path(normalized.name), request.sql)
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
