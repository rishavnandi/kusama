from __future__ import annotations

import json
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import modal

from kusama.datasets import (
    build_dataset_distributions,
    normalize_dataset,
    profile_normalized_dataset,
    sample_dataset,
    transform_dataset,
    validate_dataset,
)
from kusama.resilience import retry_transient
from kusama.remote_execution import reports_remote_completion
from kusama.store import (
    BUCKET,
    download_storage_object,
    get_client,
    record_dataset_ingestion_step,
)

APP_NAME = "kusama-ingestion"
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_NORMALIZED_BYTES = 50 * 1024 * 1024
# Leave room for runtime, provenance, and callback envelope fields beneath the
# database's 1 MiB persisted-result ceiling.
MAX_STAGE_RESULT_BYTES = 900 * 1024
MODAL_RUNTIME_PACKAGES = (
    "duckdb==1.5.4",
    "redis==8.0.1",
    "supabase==2.31.0",
    "tenacity==9.1.4",
)

image = (
    modal.Image.debian_slim(python_version="3.14")
    .uv_pip_install(*MODAL_RUNTIME_PACKAGES)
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
    _upload_artifact(path, source, "application/vnd.apache.parquet")


def _upload_artifact(path: str, source: Path, content_type: str) -> None:
    retry_transient(
        lambda: (
            get_client()
            .storage.from_(BUCKET)
            .upload(
                path,
                source,
                {
                    "content-type": content_type,
                    "upsert": "true",
                },
            )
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


def _bounded_transform_result(profile: dict, preview: list[dict]) -> dict:
    result = {"profile": _bounded_profile_result(profile), "preview": preview}
    while result["preview"]:
        try:
            return _bounded_stage_result(result)
        except ValueError:
            result["preview"].pop()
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
            profile = profile_normalized_dataset(normalized).model_dump(mode="json")
            distributions = build_dataset_distributions(normalized)
            distribution_file = root / "distributions.json"
            distribution_file.write_text(
                json.dumps(distributions, separators=(",", ":")),
                encoding="utf-8",
            )
            distribution_path = dataset["normalized_path"].rsplit("/", 1)[0]
            distribution_path += "/distributions.json"
            _upload_artifact(
                distribution_path,
                distribution_file,
                "application/json",
            )
            profile.update(
                distribution_path=distribution_path,
                distribution_status=distributions["status"],
            )
            return _bounded_profile_result(profile)

        preview = sample_dataset(normalized)
        while preview:
            result = {"preview": preview}
            try:
                return _bounded_stage_result(result)
            except ValueError:
                preview.pop()
        return {"preview": []}


def execute_transform_run(
    source_version_id: str,
    output_version_id: str,
    sql: str,
) -> dict:
    source_dataset = _dataset_version(source_version_id)
    output_dataset = _dataset_version(output_version_id)
    if source_dataset["status"] != "ready" or output_dataset["status"] != "processing":
        raise ValueError("Dataset transformation is not active")

    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source.parquet"
        output = root / "output.parquet"
        download_storage_object(source_dataset["normalized_path"], source)
        transform_dataset(source, sql, output)
        _upload_normalized(output_dataset["normalized_path"], output)

        profile = profile_normalized_dataset(output).model_dump(mode="json")
        distributions = build_dataset_distributions(output)
        distribution_file = root / "distributions.json"
        distribution_file.write_text(
            json.dumps(distributions, separators=(",", ":")), encoding="utf-8"
        )
        distribution_path = output_dataset["normalized_path"].rsplit("/", 1)[0]
        distribution_path += "/distributions.json"
        _upload_artifact(distribution_path, distribution_file, "application/json")
        profile.update(
            distribution_path=distribution_path,
            distribution_status=distributions["status"],
        )
        return _bounded_transform_result(profile, sample_dataset(output))


@app.function(
    image=image,
    cpu=2.0,
    memory=2048,
    timeout=900,
    block_network=True,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def parse_dataset_source(request: dict) -> dict:
    """Parse an untrusted upload without platform secrets or network access."""
    started = perf_counter()
    source_bytes = request.get("source_bytes")
    source_format = request.get("source_format")
    if not isinstance(source_bytes, bytes) or not source_bytes:
        raise ValueError("Dataset source is unavailable")
    if len(source_bytes) > MAX_SOURCE_BYTES or not isinstance(source_format, str):
        raise ValueError("Dataset exceeds the ingestion size limit")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / f"source.{source_format}"
        normalized = root / "normalized.parquet"
        source.write_bytes(source_bytes)
        validate_dataset(source)
        normalize_dataset(source, normalized)
        if normalized.stat().st_size > MAX_NORMALIZED_BYTES:
            raise ValueError("Normalized dataset exceeds the ingestion size limit")
        profile = profile_normalized_dataset(normalized).model_dump(mode="json")
        distributions = build_dataset_distributions(normalized)
        return {
            "source_checksum": _checksum(source),
            "normalized_bytes": normalized.read_bytes(),
            "profile": _bounded_profile_result(profile),
            "distributions": distributions,
            "preview": _bounded_transform_result({}, sample_dataset(normalized))[
                "preview"
            ],
            "child_runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


@app.function(
    image=image,
    cpu=2.0,
    memory=2048,
    timeout=600,
    block_network=True,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def transform_dataset_source(request: dict) -> dict:
    """Run customer SQL without platform secrets, Modal access, or a network."""
    started = perf_counter()
    source_bytes = request.get("source_bytes")
    sql = request.get("sql")
    if (
        not isinstance(source_bytes, bytes)
        or not source_bytes
        or len(source_bytes) > MAX_NORMALIZED_BYTES
        or not isinstance(sql, str)
        or not 1 <= len(sql) <= 20_000
    ):
        raise ValueError("Dataset transformation request is invalid")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source.parquet"
        output = root / "output.parquet"
        source.write_bytes(source_bytes)
        transform_dataset(source, sql, output)
        if output.stat().st_size > MAX_NORMALIZED_BYTES:
            raise ValueError("Dataset transformation output exceeds the storage limit")
        profile = profile_normalized_dataset(output).model_dump(mode="json")
        distributions = build_dataset_distributions(output)
        return {
            "normalized_bytes": output.read_bytes(),
            "profile": _bounded_profile_result(profile),
            "distributions": distributions,
            "preview": _bounded_transform_result({}, sample_dataset(output))["preview"],
            "child_runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=2.0,
    memory=2048,
    timeout=1200,
    max_containers=4,
)
@reports_remote_completion
def run_dataset_ingestion(request: dict) -> dict:
    started_at = perf_counter()
    version_id = request["version_id"]
    dataset = _dataset_version(version_id)
    if dataset["status"] != "processing":
        raise ValueError("Dataset ingestion is not active")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / f"source.{dataset['source_format']}"
        normalized = root / "normalized.parquet"
        distribution_file = root / "distributions.json"
        record_dataset_ingestion_step(
            version_id,
            "validating",
            10,
            run_id=request.get("inngest_run_id"),
        )
        download_storage_object(dataset["source_path"], source)
        if source.stat().st_size != int(dataset["size_bytes"]):
            raise ValueError("Dataset size changed after upload")
        if source.stat().st_size > MAX_SOURCE_BYTES:
            raise ValueError("Dataset exceeds the ingestion size limit")
        parsed = parse_dataset_source.remote(
            {
                "source_bytes": source.read_bytes(),
                "source_format": dataset["source_format"],
            }
        )
        checksum = parsed.pop("source_checksum")
        child_runtime_ms = parsed.pop("child_runtime_ms")
        record_dataset_ingestion_step(
            version_id, "validating", 20, source_checksum=checksum
        )
        record_dataset_ingestion_step(version_id, "normalizing", 25)
        normalized.write_bytes(parsed.pop("normalized_bytes"))
        _upload_normalized(dataset["normalized_path"], normalized)
        record_dataset_ingestion_step(version_id, "normalizing", 45)
        record_dataset_ingestion_step(version_id, "profiling", 50)
        distribution_path = dataset["normalized_path"].rsplit("/", 1)[0]
        distribution_path += "/distributions.json"
        distributions = parsed.pop("distributions")
        distribution_file.write_text(
            json.dumps(distributions, separators=(",", ":")), encoding="utf-8"
        )
        _upload_artifact(distribution_path, distribution_file, "application/json")
        parsed["profile"].update(
            distribution_path=distribution_path,
            distribution_status=distributions["status"],
        )
        parsed["profile"] = _bounded_profile_result(parsed["profile"])
        record_dataset_ingestion_step(version_id, "profiling", 75)
        record_dataset_ingestion_step(version_id, "sampling", 80)
        record_dataset_ingestion_step(version_id, "sampling", 90)
        record_dataset_ingestion_step(version_id, "finalizing", 95)
        metadata = _bounded_transform_result(parsed["profile"], parsed["preview"])
        return {
            **metadata,
            "runtime_ms": max(0, int((perf_counter() - started_at) * 1000)),
            "child_runtime_ms": child_runtime_ms,
        }


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=2.0,
    memory=2048,
    timeout=600,
    max_containers=4,
)
@reports_remote_completion
def run_dataset_transform(request: dict) -> dict:
    started = perf_counter()
    source_dataset = _dataset_version(request["source_version_id"])
    output_dataset = _dataset_version(request["output_version_id"])
    if source_dataset["status"] != "ready" or output_dataset["status"] != "processing":
        raise ValueError("Dataset transformation is not active")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source.parquet"
        output = root / "output.parquet"
        distribution_file = root / "distributions.json"
        download_storage_object(source_dataset["normalized_path"], source)
        if source.stat().st_size > MAX_NORMALIZED_BYTES:
            raise ValueError("Source dataset exceeds the transformation limit")
        transformed = transform_dataset_source.remote(
            {"source_bytes": source.read_bytes(), "sql": request["sql"]}
        )
        child_runtime_ms = transformed.pop("child_runtime_ms")
        output.write_bytes(transformed.pop("normalized_bytes"))
        _upload_normalized(output_dataset["normalized_path"], output)
        distribution_path = output_dataset["normalized_path"].rsplit("/", 1)[0]
        distribution_path += "/distributions.json"
        distributions = transformed.pop("distributions")
        distribution_file.write_text(
            json.dumps(distributions, separators=(",", ":")), encoding="utf-8"
        )
        _upload_artifact(distribution_path, distribution_file, "application/json")
        transformed["profile"].update(
            distribution_path=distribution_path,
            distribution_status=distributions["status"],
        )
        metadata = _bounded_transform_result(
            transformed["profile"], transformed["preview"]
        )
        return {
            **metadata,
            "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
            "child_runtime_ms": child_runtime_ms,
        }
