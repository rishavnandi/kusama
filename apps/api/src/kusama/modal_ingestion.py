from __future__ import annotations

import json
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

import modal

from kusama.datasets import (
    normalize_dataset,
    profile_normalized_dataset,
    sample_dataset,
    validate_dataset,
)
from kusama.resilience import retry_transient
from kusama.store import BUCKET, download_storage_object, get_client

APP_NAME = "kusama-ingestion"
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_STAGE_RESULT_BYTES = 1024 * 1024

image = (
    modal.Image.debian_slim(python_version="3.14")
    .uv_pip_install(
        "duckdb==1.5.4",
        "supabase==2.31.0",
        "tenacity==9.1.4",
    )
    .add_local_python_source("kusama")
)
app = modal.App(APP_NAME)


def _dataset_version(version_id: str) -> dict:
    response = retry_transient(
        lambda: (
            get_client()
            .table("dataset_versions")
            .select(
                "id,status,source_format,source_path,normalized_path,size_bytes,"
                "source_checksum"
            )
            .eq("id", version_id)
            .single()
            .execute()
        )
    )
    if response is None or not response.data:
        raise ValueError("Dataset version not found")
    return response.data


def _upload_normalized(path: str, source: Path) -> None:
    retry_transient(
        lambda: get_client().storage.from_(BUCKET).upload(
            path,
            source,
            {
                "content-type": "application/vnd.apache.parquet",
                "upsert": "true",
            },
        )
    )


def _checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _bounded_stage_result(result: dict) -> dict:
    if len(json.dumps(result, separators=(",", ":")).encode()) > MAX_STAGE_RESULT_BYTES:
        raise ValueError("Dataset metadata exceeds the ingestion metadata limit")
    return result


def _bounded_profile_result(result: dict) -> dict:
    try:
        return _bounded_stage_result(result)
    except ValueError:
        for column in result.get("columns", []):
            column["sample"] = None
        return _bounded_stage_result(result)


def execute_ingestion_stage(stage: str, version_id: str) -> dict:
    dataset = _dataset_version(version_id)
    if dataset["status"] != "processing":
        raise ValueError("Dataset ingestion is not active")

    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / f"source.{dataset['source_format']}"
        normalized = root / "normalized.parquet"

        if stage in {"validate", "normalize"}:
            download_storage_object(dataset["source_path"], source)
        elif stage in {"profile", "sample"}:
            download_storage_object(dataset["normalized_path"], normalized)
        else:
            raise ValueError("Unknown dataset ingestion stage")

        if stage == "validate":
            if source.stat().st_size != int(dataset["size_bytes"]):
                raise ValueError("Dataset size changed after upload")
            if source.stat().st_size > MAX_SOURCE_BYTES:
                raise ValueError("Dataset exceeds the ingestion size limit")
            validate_dataset(source)
            return {"source_checksum": _checksum(source)}

        if stage == "normalize":
            if not dataset.get("source_checksum"):
                raise ValueError("Dataset validation checksum is missing")
            if _checksum(source) != dataset["source_checksum"]:
                raise ValueError("Dataset source changed after validation")
            normalize_dataset(source, normalized)
            _upload_normalized(dataset["normalized_path"], normalized)
            return {}

        if stage == "profile":
            return _bounded_profile_result(
                profile_normalized_dataset(normalized).model_dump(mode="json")
            )

        preview = sample_dataset(normalized)
        while preview:
            result = {"preview": preview}
            try:
                return _bounded_stage_result(result)
            except ValueError:
                preview.pop()
        return {"preview": []}


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("kusama-supabase")],
    cpu=2.0,
    memory=2048,
    ephemeral_disk=1024,
    timeout=600,
    max_containers=4,
)
def run_ingestion_stage(stage: str, version_id: str) -> dict:
    return execute_ingestion_stage(stage, version_id)
