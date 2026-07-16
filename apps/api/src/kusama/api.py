from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import inngest.fast_api
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from kusama.agent import stream_dataset_chat
from kusama.auth import authenticated_user_id
from kusama.datasets import DatasetQueryError, QueryResult, query_dataset
from kusama.store import (
    DatasetNotFoundError,
    ProjectNotFoundError,
    WorkspacePermissionError,
    WorkspaceNotFoundError,
    activate_project,
    archive_project,
    create_project,
    create_pending_dataset,
    create_workspace,
    cancel_dataset_upload,
    create_dataset_upload_intent,
    delete_agent_thread,
    download_normalized,
    get_agent_chat,
    get_dataset,
    get_project_catalog,
    finalize_dataset_upload,
    mark_dataset_failed,
    rename_project,
)
from kusama.workflows import enqueue_dataset, functions, inngest_client

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
DATASET_REQUEST_ERROR = "Dataset could not be created."
DATASET_INGESTION_ERROR = "Dataset ingestion could not be queued."
logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Kusama API", version="0.1.0")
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


class DatasetUploadIntent(BaseModel):
    version_id: str
    bucket: str
    upload_path: str
    status: str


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


def _project_http_error(error: Exception) -> HTTPException:
    if isinstance(error, WorkspaceNotFoundError):
        return HTTPException(404, "Workspace not found")
    if isinstance(error, ProjectNotFoundError):
        return HTTPException(404, "Project not found")
    if isinstance(error, WorkspacePermissionError):
        return HTTPException(403, "Workspace write access is required")
    if isinstance(error, ValueError):
        return HTTPException(400, "Invalid project request")
    raise error


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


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
    except (ProjectNotFoundError, WorkspacePermissionError, ValueError) as error:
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
        WorkspaceNotFoundError,
        WorkspacePermissionError,
        ValueError,
    ) as error:
        raise _project_http_error(error) from error
    return ProjectCreated(project_id=project_id)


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
    "/datasets",
    response_model=DatasetCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_dataset(
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
    user_id: str = Depends(authenticated_user_id),
) -> DatasetCreated:
    filename = Path(file.filename or "").name
    extension = Path(filename).suffix.lower()
    if extension not in {".csv", ".parquet"}:
        raise HTTPException(400, "Only CSV and Parquet files are supported")

    with TemporaryDirectory() as directory:
        source = Path(directory) / f"source{extension}"
        size = 0
        version_id: str | None = None
        with source.open("wb") as output:
            while chunk := await file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Files are limited to 50 MiB")
                output.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty")

        try:
            version_id = await run_in_threadpool(
                create_pending_dataset,
                (name or Path(filename).stem).strip() or "Dataset",
                filename,
                source,
                user_id,
            )
            await enqueue_dataset(version_id, user_id)
        except ValueError as error:
            await _mark_failed_dataset(version_id, error, DATASET_REQUEST_ERROR)
            raise HTTPException(400, DATASET_REQUEST_ERROR) from error
        except WorkspacePermissionError as error:
            raise HTTPException(403, "Workspace write access is required") from error
        except RuntimeError as error:
            await _mark_failed_dataset(version_id, error, DATASET_INGESTION_ERROR)
            raise HTTPException(503, DATASET_INGESTION_ERROR) from error
        except Exception as error:
            await _mark_failed_dataset(version_id, error, DATASET_INGESTION_ERROR)
            raise HTTPException(503, DATASET_INGESTION_ERROR) from error
    return DatasetCreated(version_id=version_id, status="processing")


@app.post("/datasets/upload-intents", response_model=DatasetUploadIntent, status_code=201)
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
        claimed = await run_in_threadpool(finalize_dataset_upload, version_id, user_id)
        if claimed:
            await enqueue_dataset(version_id, user_id)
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
    return DatasetCreated(version_id=version_id, status="processing")


@app.delete("/datasets/{version_id}/upload", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_dataset_upload_route(
    version_id: str,
    user_id: str = Depends(authenticated_user_id),
) -> Response:
    try:
        await run_in_threadpool(cancel_dataset_upload, version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
    except WorkspacePermissionError as error:
        raise HTTPException(403, "Workspace write access is required") from error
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
                prompt.message,
            ):
                yield json.dumps(event) + "\n"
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
