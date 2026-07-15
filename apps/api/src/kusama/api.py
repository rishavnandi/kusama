from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from kusama.auth import authenticated_user_id
from kusama.datasets import DatasetQueryError, QueryResult, profile_dataset, query_dataset
from kusama.store import (
    DatasetNotFoundError,
    download_normalized,
    get_dataset,
    persist_dataset,
)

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


class DatasetQuery(BaseModel):
    sql: str


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/datasets",
    response_model=DatasetCreated,
    status_code=status.HTTP_201_CREATED,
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

        normalized = Path(directory) / "normalized.parquet"
        try:
            profile = await run_in_threadpool(profile_dataset, source, normalized)
            version_id = await run_in_threadpool(
                persist_dataset,
                (name or Path(filename).stem).strip() or "Dataset",
                filename,
                source,
                normalized,
                profile,
                user_id,
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except RuntimeError as error:
            raise HTTPException(503, str(error)) from error
        except Exception as error:
            raise HTTPException(422, f"Dataset ingestion failed: {error}") from error
    return DatasetCreated(version_id=version_id)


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
