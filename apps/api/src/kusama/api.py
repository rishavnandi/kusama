from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import inngest.fast_api
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from kusama.agent import stream_dataset_chat
from kusama.auth import authenticated_user_id
from kusama.datasets import DatasetQueryError, QueryResult, query_dataset
from kusama.store import (
    DatasetNotFoundError,
    create_pending_dataset,
    download_normalized,
    get_agent_chat,
    get_dataset,
    mark_dataset_failed,
)
from kusama.workflows import enqueue_dataset, functions, inngest_client

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024

app = FastAPI(title="Kusama API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("WEB_URL", "http://localhost:3000")],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class DatasetCreated(BaseModel):
    version_id: str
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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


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
            raise HTTPException(400, str(error)) from error
        except RuntimeError as error:
            raise HTTPException(503, str(error)) from error
        except Exception as error:
            if "version_id" in locals():
                await run_in_threadpool(mark_dataset_failed, version_id, str(error))
            raise HTTPException(503, "Dataset ingestion could not be queued") from error
    return DatasetCreated(version_id=version_id, status="processing")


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
        dataset = get_dataset(version_id, user_id)
    except DatasetNotFoundError as error:
        raise HTTPException(404, "Dataset version not found") from error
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
            yield json.dumps(
                {
                    "type": "error",
                    "message": "The agent could not complete this analysis.",
                }
            ) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


inngest.fast_api.serve(app, inngest_client, functions)
