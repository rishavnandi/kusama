from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tarfile
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import urlparse
from urllib.request import urlretrieve

import modal

from kusama.remote_execution import reports_remote_completion
from kusama.store import register_remote_child_execution

APP_NAME = "kusama-product"
ARTIFACT_BUCKET = "artifacts"
MAX_BATCH_ROWS = 1_000_000
MAX_CONNECTOR_SOURCE_BYTES = 50 * 1024 * 1024
MAX_DATASET_OUTPUT_BYTES = 50 * 1024 * 1024
MAX_REMOTE_METADATA_BYTES = 512 * 1024
MAX_INFERENCE_RESPONSE_BYTES = 1024 * 1024
MAX_REQUESTED_TIMEOUT_SECONDS = 3600
ISOLATED_CHILD_TIMEOUT_OVERHEAD_SECONDS = 60
ISOLATED_HANDOFF_MOUNT_PATH = "/mnt/kusama-handoff"
MAX_MODEL_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024
MAX_TRAINING_METADATA_BYTES = 8 * 1024 * 1024
_MODEL_CACHE: dict[str, object] = {}
logger = logging.getLogger(__name__)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install(
        "autogluon.tabular==1.5.0",
        "cryptography==46.0.5",
        "composio==0.18.0",
        "duckdb==1.5.4",
        "fastapi==0.139.0",
        "openpyxl==3.1.5",
        "psycopg[binary]==3.3.3",
        "pyarrow==20.0.0",
        "jsonschema==4.26.0",
        "redis==8.0.1",
        "supabase==2.31.0",
        "tenacity==9.1.4",
    )
    .add_local_python_source("kusama")
)
app = modal.App(APP_NAME)


def _client():
    from supabase import create_client

    return create_client(
        os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    )


def _download(bucket: str, path: str, destination: Path) -> None:
    destination.write_bytes(_client().storage.from_(bucket).download(path))


def _upload_to(bucket: str, path: str, source: Path, content_type: str) -> None:
    client = _client()
    client.storage.from_(bucket).upload(
        path, source, {"content-type": content_type, "upsert": "false"}
    )


def _remove_uploaded(bucket: str, paths: list[str]) -> None:
    try:
        _client().storage.from_(bucket).remove(sorted(set(paths)))
    except Exception:
        logger.exception("Unable to remove failed %s upload bundle", bucket)


def _handoff_manifest(*paths: Path) -> dict[str, dict]:
    manifest: dict[str, dict] = {}
    mount = Path(ISOLATED_HANDOFF_MOUNT_PATH).resolve()
    for path in paths:
        resolved = path.resolve(strict=True)
        try:
            relative = resolved.relative_to(mount)
        except ValueError as error:
            raise ValueError("Isolated handoff output escaped its mount") from error
        if len(relative.parts) != 1 or not resolved.is_file():
            raise ValueError("Isolated handoff output is invalid")
        with resolved.open("rb") as stream:
            checksum = file_digest(stream, "sha256").hexdigest()
        manifest[relative.name] = {
            "size_bytes": resolved.stat().st_size,
            "checksum_sha256": checksum,
        }
    subprocess.run(
        ["sync", ISOLATED_HANDOFF_MOUNT_PATH],
        check=True,
        capture_output=True,
        text=True,
    )
    return manifest


def _restore_handoff_file(
    volume,
    manifest: dict,
    name: str,
    destination: Path,
    maximum_bytes: int,
) -> None:
    if Path(name).name != name:
        raise ValueError("Isolated handoff filename is invalid")
    entry = manifest.get(name) if isinstance(manifest, dict) else None
    if not isinstance(entry, dict):
        raise ValueError("Isolated handoff manifest is incomplete")
    expected_size = entry.get("size_bytes")
    expected_checksum = entry.get("checksum_sha256")
    if (
        not isinstance(expected_size, int)
        or isinstance(expected_size, bool)
        or expected_size < 0
        or expected_size > maximum_bytes
        or not isinstance(expected_checksum, str)
        or not re.fullmatch(r"[0-9a-f]{64}", expected_checksum)
    ):
        raise ValueError("Isolated handoff manifest is invalid")

    digest = sha256()
    total = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("wb") as output:
            for chunk in volume.read_file(name):
                if not isinstance(chunk, bytes):
                    raise ValueError("Isolated handoff returned invalid bytes")
                total += len(chunk)
                if total > maximum_bytes:
                    raise ValueError("Isolated handoff output exceeds its limit")
                digest.update(chunk)
                output.write(chunk)
        if total != expected_size or digest.hexdigest() != expected_checksum:
            raise ValueError("Isolated handoff output failed integrity validation")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _bounded_dataset_metadata(profile: dict, preview: list[dict]) -> dict:
    result = {"profile": profile, "preview": preview}
    encoded = json.dumps(result, default=str, separators=(",", ":")).encode()
    if len(encoded) > MAX_REMOTE_METADATA_BYTES:
        raise ValueError("Dataset metadata exceeds the remote result limit")
    return result


def _upload(path: str, source: Path, content_type: str) -> dict:
    _upload_to(ARTIFACT_BUCKET, path, source, content_type)
    with source.open("rb") as stream:
        checksum = file_digest(stream, "sha256").hexdigest()
    return {
        "storage_path": path,
        "checksum_sha256": checksum,
        "media_type": content_type,
        "size_bytes": source.stat().st_size,
    }


def _dataset_path(version_id: str) -> str:
    response = (
        _client()
        .table("dataset_versions")
        .select("normalized_path,status")
        .eq("id", version_id)
        .single()
        .execute()
    )
    if not response.data or response.data["status"] != "ready":
        raise ValueError("Dataset version is not ready")
    return response.data["normalized_path"]


def _artifact(path: str, source: Path, kind: str, media_type: str) -> dict:
    return {**_upload(path, source, media_type), "kind": kind, "metadata": {}}


def _bounded_dataset_payload(frame, output: Path, started: float) -> dict:
    from kusama.datasets import (
        build_dataset_distributions,
        profile_normalized_dataset,
        sample_dataset,
    )

    if len(frame) > MAX_BATCH_ROWS:
        raise ValueError("Dataset output row limit exceeded")
    frame.to_parquet(output, index=False)
    if output.stat().st_size > MAX_DATASET_OUTPUT_BYTES:
        raise ValueError("Normalized dataset output exceeds the storage limit")
    return {
        "normalized_bytes": output.read_bytes(),
        "row_count": len(frame),
        "column_count": len(frame.columns),
        "profile": profile_normalized_dataset(output).model_dump(mode="json"),
        "distributions": build_dataset_distributions(output),
        "preview": sample_dataset(output),
        "child_runtime_ms": max(0, int((perf_counter() - started) * 1000)),
    }


def _store_connector_metadata(
    payload: dict, dataset_path: str, directory: Path
) -> dict:
    distributions = payload.pop("distributions")
    distribution_path = dataset_path.rsplit("/", 1)[0] + "/distributions.json"
    profile = payload.pop("profile")
    profile.update(
        distribution_path=distribution_path,
        distribution_status=distributions["status"],
    )
    metadata = _bounded_dataset_metadata(profile, payload.pop("preview"))
    distribution_file = directory / "distributions.json"
    distribution_file.write_text(
        json.dumps(distributions, separators=(",", ":")), encoding="utf-8"
    )
    _upload_to("datasets", distribution_path, distribution_file, "application/json")
    return metadata


@app.function(
    image=image,
    cpu=2,
    memory=4096,
    timeout=600,
    block_network=True,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def normalize_connector_source(request: dict) -> dict:
    """Normalize an untrusted connector file without platform credentials."""
    started = perf_counter()
    source_bytes = request.get("source_bytes")
    suffix = request.get("suffix")
    if not isinstance(source_bytes, bytes) or not source_bytes:
        raise ValueError("Connector source is unavailable")
    if len(source_bytes) > MAX_CONNECTOR_SOURCE_BYTES or suffix not in {
        ".csv",
        ".parquet",
        ".pq",
        ".xlsx",
    }:
        raise ValueError("Connector source is not supported")
    import pandas as pd

    with TemporaryDirectory() as directory:
        source = Path(directory) / f"source{suffix}"
        output = Path(directory) / "connector.parquet"
        source.write_bytes(source_bytes)
        _validate_connector_source(source)
        if suffix == ".csv":
            frame = pd.read_csv(source)
        elif suffix in {".parquet", ".pq"}:
            frame = pd.read_parquet(source)
        else:
            frame = pd.read_excel(source)
        return _bounded_dataset_payload(frame, output, started)


@app.function(
    image=image,
    cpu=2,
    memory=4096,
    timeout=600,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def extract_postgres_resource(request: dict) -> dict:
    """Talk to an untrusted database without any Kusama platform secrets."""
    started = perf_counter()
    import pandas as pd
    import psycopg

    dsn = request.get("dsn")
    resource = request.get("resource")
    if (
        not isinstance(dsn, str)
        or not isinstance(resource, str)
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", resource)
    ):
        raise ValueError("Connector request is invalid")
    schema, table = resource.split(".")
    with (
        TemporaryDirectory() as directory,
        psycopg.connect(dsn, connect_timeout=10) as connection,
    ):
        output = Path(directory) / "connector.parquet"
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = '10min'")
        frame = pd.read_sql_query(
            f'SELECT * FROM "{schema}"."{table}" LIMIT {MAX_BATCH_ROWS + 1}',
            connection,
        )
        return _bounded_dataset_payload(frame, output, started)


def _emit_log(run_id: str, message: str) -> None:
    if not os.environ.get("REDIS_URL"):
        return
    from redis import Redis
    from redis.exceptions import RedisError

    try:
        Redis.from_url(os.environ["REDIS_URL"], decode_responses=True).xadd(
            f"kusama:run:{run_id}:logs",
            {"level": "info", "message": message, "metadata": "{}"},
            maxlen=2000,
            approximate=True,
        )
    except RedisError:
        logger.warning("Unable to append live logs for run %s", run_id, exc_info=True)


def _split_training_frame(frame, target: str, task: str, config: dict):
    from sklearn.model_selection import train_test_split

    split = config.get("split") or {}
    fraction = float(split.get("validation_fraction", 0.2))
    seed = int(split.get("random_seed", 42))
    strategy = split.get("strategy", "random")
    if strategy == "stratified" and task == "regression":
        raise ValueError("Regression does not support stratified splitting")
    if strategy == "time":
        time_column = split.get("time_column")
        if not time_column or time_column not in frame.columns:
            raise ValueError("Training time split column is not available")
        ordered = frame.sort_values(time_column, kind="stable")
        validation_rows = max(1, int(len(ordered) * fraction))
        if validation_rows >= len(ordered):
            raise ValueError("Training split requires at least two rows")
        return ordered.iloc[:-validation_rows], ordered.iloc[-validation_rows:]

    stratify = (
        frame[target] if strategy == "stratified" and task != "regression" else None
    )
    try:
        return train_test_split(
            frame,
            test_size=fraction,
            random_state=seed,
            stratify=stratify,
        )
    except ValueError as error:
        raise ValueError(
            "Dataset cannot satisfy the configured training split"
        ) from error


def _with_requested_compute(
    function,
    compute: dict,
    timeout_overhead: int = 0,
    volumes: dict[str, modal.Volume] | None = None,
):
    gpu = compute.get("gpu", "none")
    gpu_count = int(compute.get("gpu_count", 1))
    requested_timeout = min(
        MAX_REQUESTED_TIMEOUT_SECONDS,
        int(compute.get("timeout_seconds", 600)),
    )
    timeout = max(30, requested_timeout + timeout_overhead)
    options = {
        "cpu": float(compute.get("cpu", 2)),
        "memory": int(compute.get("memory_mb", 2048)),
        "gpu": (
            None
            if gpu == "none"
            else gpu
            if gpu_count == 1
            else f"{gpu}:{gpu_count}"
        ),
        "timeout": timeout,
    }
    if volumes is not None:
        options["volumes"] = volumes
    return function.with_options(**options)


@app.function(
    image=image,
    cpu=4,
    memory=16384,
    timeout=3600,
    max_containers=2,
    block_network=True,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def train_model_source(request: dict) -> dict:
    """Train on canonical data without platform credentials or provider tokens."""
    import pandas as pd
    from autogluon.tabular import TabularPredictor

    started = perf_counter()
    config = request.get("config")
    dataset_bytes = request.get("dataset_bytes")
    if not isinstance(config, dict) or not isinstance(dataset_bytes, bytes):
        raise ValueError("Training input is unavailable")
    target = config["target"]
    logs = ["Training worker started"]
    with TemporaryDirectory() as directory:
        root = Path(directory)
        handoff_root = Path(ISOLATED_HANDOFF_MOUNT_PATH)
        dataset_file = root / "dataset.parquet"
        model_dir = root / "model"
        dataset_file.write_bytes(dataset_bytes)
        frame = pd.read_parquet(dataset_file)
        logs.append(f"Loaded {len(frame)} rows")
        if target not in frame.columns:
            raise ValueError("Training target is not present in the dataset")
        features = config.get("feature_columns") or [
            column for column in frame.columns if column != target
        ]
        excluded = set(config.get("excluded_columns") or [])
        features = [column for column in features if column not in excluded]
        if not features:
            raise ValueError("Training requires at least one feature")
        training_frame, validation_frame = _split_training_frame(
            frame[[*features, target]],
            target,
            config.get("task", "binary_classification"),
            config,
        )
        predictor = TabularPredictor(
            label=target,
            path=str(model_dir),
            eval_metric=config.get("primary_metric", "accuracy"),
        ).fit(
            training_frame,
            time_limit=config.get("search", {}).get("timeout_seconds", 600),
            presets="medium_quality",
        )
        fit_runtime_ms = int((perf_counter() - started) * 1000)
        logs.append(f"Training completed in {fit_runtime_ms}ms")
        leaderboard = predictor.leaderboard(validation_frame, silent=True)
        archive = handoff_root / "model.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(model_dir, arcname="model")
        metrics_file = handoff_root / "metrics.json"
        metrics = {
            "leaderboard": leaderboard.head(100).to_dict(orient="records"),
            "evaluation": predictor.evaluate(validation_frame, silent=True),
            "split": {
                **(config.get("split") or {}),
                "training_rows": len(training_frame),
                "validation_rows": len(validation_frame),
            },
        }
        metrics_file.write_text(json.dumps(metrics, default=str), encoding="utf-8")
        logs_file = handoff_root / "training.jsonl"
        logs_file.write_text(
            "".join(
                json.dumps({"level": "info", "message": line}) + "\n" for line in logs
            ),
            encoding="utf-8",
        )
        candidates = []
        for rank, row in enumerate(metrics["leaderboard"], start=1):
            score = row.get("score_val", row.get("score_test"))
            candidates.append(
                {
                    "rank": rank,
                    "algorithm": str(row.get("model", f"candidate-{rank}")),
                    "metrics": {
                        "primary_score": score,
                        "predictor_model": str(row.get("model", f"candidate-{rank}")),
                    },
                    "runtime_ms": int(row.get("fit_time", 0) * 1000),
                }
            )
        return {
            "handoff": _handoff_manifest(archive, metrics_file, logs_file),
            "candidates": candidates,
            "child_runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-redis"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=1,
    memory=1024,
    timeout=3600,
    max_containers=2,
)
@reports_remote_completion
def train_model(run: dict) -> dict:
    """Move trusted bytes and artifacts; all model parsing runs without secrets."""
    started = perf_counter()
    payload = run["command_payload"]
    _emit_log(run["id"], "Training worker started")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        dataset_file = root / "dataset.parquet"
        _download(
            "datasets", _dataset_path(payload["dataset_version_id"]), dataset_file
        )
        archive = root / "model.tar.gz"
        metrics_file = root / "metrics.json"
        logs_file = root / "training.jsonl"
        with modal.Volume.ephemeral(version=2) as handoff:
            child = _with_requested_compute(
                train_model_source,
                run.get("compute_profile") or {},
                timeout_overhead=ISOLATED_CHILD_TIMEOUT_OVERHEAD_SECONDS,
                volumes={ISOLATED_HANDOFF_MOUNT_PATH: handoff},
            )
            result = child.remote(
                {
                    "dataset_bytes": dataset_file.read_bytes(),
                    "config": payload["config"],
                }
            )
            child_runtime_ms = result.pop("child_runtime_ms")
            manifest = result.pop("handoff", None)
            _restore_handoff_file(
                handoff,
                manifest,
                "model.tar.gz",
                archive,
                MAX_MODEL_ARTIFACT_BYTES,
            )
            _restore_handoff_file(
                handoff,
                manifest,
                "metrics.json",
                metrics_file,
                MAX_TRAINING_METADATA_BYTES,
            )
            _restore_handoff_file(
                handoff,
                manifest,
                "training.jsonl",
                logs_file,
                MAX_TRAINING_METADATA_BYTES,
            )

        base_path = f"{run['project_id']}/{run['id']}"
        artifact_path = f"{base_path}/model.tar.gz"
        expected_paths = [
            artifact_path,
            f"{base_path}/metrics.json",
            f"{base_path}/training.jsonl",
        ]
        try:
            artifacts = [
                _artifact(artifact_path, archive, "model", "application/gzip"),
                _artifact(
                    expected_paths[1], metrics_file, "metrics", "application/json"
                ),
                _artifact(
                    expected_paths[2],
                    logs_file,
                    "logs",
                    "application/x-ndjson",
                ),
            ]
            for candidate in result["candidates"]:
                candidate["artifact_storage_path"] = artifact_path
            _emit_log(run["id"], "Training worker completed")
            return {
                "artifacts": artifacts,
                "candidates": result["candidates"],
                "cost_usd": 0,
                "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
                "child_runtime_ms": child_runtime_ms,
            }
        except BaseException:
            _remove_uploaded(ARTIFACT_BUCKET, expected_paths)
            raise


def _deployment_context(deployment_id: str, project_id: str) -> tuple[dict, str, str | None]:
    response = (
        _client()
        .table("deployments")
        .select(
            "id,project_id,active_model_version_id,"
            "model_versions(model_artifact_id,"
            "experiment_candidates(metrics),artifacts(storage_path))"
        )
        .eq("id", deployment_id)
        .eq("project_id", project_id)
        .eq("status", "active")
        .single()
        .execute()
    )
    if not response.data:
        raise ValueError("Deployment is not active")
    model = response.data["model_versions"]
    model_name = model["experiment_candidates"]["metrics"].get("predictor_model")
    return response.data, model["artifacts"]["storage_path"], model_name


def _load_cached_deployment(request: dict):
    from autogluon.tabular import TabularPredictor

    version_id = request.get("model_version_id")
    model_url = request.get("model_url")
    input_schema = request.get("input_schema")
    if (
        not isinstance(version_id, str)
        or not isinstance(model_url, str)
        or not isinstance(input_schema, dict)
    ):
        raise ValueError("Prediction model context is invalid")
    if version_id not in _MODEL_CACHE:
        root = Path("/tmp/kusama-model-cache") / version_id
        root.mkdir(parents=True, exist_ok=True)
        model_dir = root / "model"
        if not model_dir.exists():
            archive = root / "model.tar.gz"
            urlretrieve(model_url, archive)
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(root, filter="data")
        _MODEL_CACHE.clear()
        _MODEL_CACHE[version_id] = TabularPredictor.load(str(model_dir))
    return input_schema, _MODEL_CACHE[version_id], request.get("model_name")


@app.function(
    image=image,
    cpu=2,
    memory=8192,
    timeout=1740,
    block_network=True,
    restrict_modal_access=True,
    single_use_containers=True,
    _experimental_restrict_output=True,
)
def batch_prediction_source(request: dict) -> dict:
    """Load model/data and predict without any Kusama platform credentials."""
    import pandas as pd
    from autogluon.tabular import TabularPredictor

    started = perf_counter()
    model_bytes = request.get("model_bytes")
    dataset_bytes = request.get("dataset_bytes")
    if not isinstance(model_bytes, bytes) or not isinstance(dataset_bytes, bytes):
        raise ValueError("Batch prediction input is unavailable")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        handoff_root = Path(ISOLATED_HANDOFF_MOUNT_PATH)
        archive = root / "model.tar.gz"
        source = root / "input.parquet"
        output = handoff_root / "predictions.parquet"
        archive.write_bytes(model_bytes)
        source.write_bytes(dataset_bytes)
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(root, filter="data")
        predictor = TabularPredictor.load(str(root / "model"))
        frame = pd.read_parquet(source)
        if len(frame) > MAX_BATCH_ROWS:
            raise ValueError("Batch prediction row limit exceeded")
        result = frame.copy()
        result["prediction"] = predictor.predict(
            frame, model=request.get("model_name")
        )
        try:
            probabilities = predictor.predict_proba(
                frame, model=request.get("model_name")
            )
            for column in probabilities.columns:
                result[f"probability_{column}"] = probabilities[column]
        except AssertionError:
            pass
        payload = _bounded_dataset_payload(result, output, started)
        payload.pop("normalized_bytes")
        payload["handoff"] = _handoff_manifest(output)
        return payload


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=1,
    memory=1024,
    timeout=1800,
    max_containers=4,
)
@reports_remote_completion
def run_batch_prediction(run: dict) -> dict:
    started = perf_counter()
    payload = run["command_payload"]
    with TemporaryDirectory() as directory:
        root = Path(directory)
        deployment, model_path, model_name = _deployment_context(
            payload["deployment_id"], run["project_id"]
        )
        archive = root / "model.tar.gz"
        source = root / "input.parquet"
        output = root / "predictions.parquet"
        _download(ARTIFACT_BUCKET, model_path, archive)
        _download("datasets", _dataset_path(payload["dataset_version_id"]), source)
        with modal.Volume.ephemeral(version=2) as handoff:
            child = _with_requested_compute(
                batch_prediction_source,
                run.get("compute_profile") or {},
                timeout_overhead=ISOLATED_CHILD_TIMEOUT_OVERHEAD_SECONDS,
                volumes={ISOLATED_HANDOFF_MOUNT_PATH: handoff},
            )
            result = child.remote(
                {
                    "model_bytes": archive.read_bytes(),
                    "dataset_bytes": source.read_bytes(),
                    "model_name": model_name,
                }
            )
            manifest = result.pop("handoff", None)
            _restore_handoff_file(
                handoff,
                manifest,
                "predictions.parquet",
                output,
                MAX_DATASET_OUTPUT_BYTES,
            )
        path = f"{run['project_id']}/{run['id']}/predictions.parquet"
        dataset_path = f"{run['project_id']}/batch/{run['id']}/normalized.parquet"
        distribution_path = dataset_path.rsplit("/", 1)[0] + "/distributions.json"
        try:
            metadata = _store_connector_metadata(result, dataset_path, root)
            artifact = _artifact(
                path, output, "prediction_output", "application/vnd.apache.parquet"
            )
            _upload_to(
                "datasets", dataset_path, output, "application/vnd.apache.parquet"
            )
            return {
                "artifacts": [artifact],
                "artifact_storage_path": path,
                "deployment_id": deployment["id"],
                "row_count": result["row_count"],
                "column_count": result["column_count"],
                "size_bytes": output.stat().st_size,
                "dataset_storage_path": dataset_path,
                **metadata,
                "child_runtime_ms": result["child_runtime_ms"],
                "cost_usd": 0,
                "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
            }
        except BaseException:
            _remove_uploaded("datasets", [dataset_path, distribution_path])
            _remove_uploaded(ARTIFACT_BUCKET, [path])
            raise


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-connectors"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=2,
    memory=4096,
    timeout=900,
    max_containers=2,
)
@reports_remote_completion
def import_postgres_resource(run: dict) -> dict:
    from cryptography.fernet import Fernet

    started = perf_counter()
    payload = run["command_payload"]
    resource = payload["resource"]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", resource):
        raise ValueError("Connector resource must be a qualified table name")
    response = (
        _client()
        .table("connections")
        .select("encrypted_credentials")
        .eq("id", payload["connection_id"])
        .eq("project_id", run["project_id"])
        .eq("created_by", run["actor_id"])
        .single()
        .execute()
    )
    if not response.data:
        raise ValueError("Connection is not available")
    dsn = (
        Fernet(os.environ["KUSAMA_CREDENTIAL_KEY"].encode())
        .decrypt(response.data["encrypted_credentials"].encode())
        .decode()
    )
    with TemporaryDirectory() as directory:
        output = Path(directory) / "connector.parquet"
        extracted = extract_postgres_resource.remote({"dsn": dsn, "resource": resource})
        output.write_bytes(extracted.pop("normalized_bytes"))
        path = f"{run['project_id']}/{run['id']}/connector.parquet"
        dataset_path = f"{run['project_id']}/connector/{run['id']}/normalized.parquet"
        distribution_path = dataset_path.rsplit("/", 1)[0] + "/distributions.json"
        try:
            metadata = _store_connector_metadata(
                extracted, dataset_path, Path(directory)
            )
            _upload_to(
                "datasets", dataset_path, output, "application/vnd.apache.parquet"
            )
            artifact = _artifact(
                path, output, "analysis_result", "application/vnd.apache.parquet"
            )
            return {
                "artifacts": [artifact],
                "row_count": extracted["row_count"],
                "column_count": extracted["column_count"],
                "size_bytes": output.stat().st_size,
                "dataset_storage_path": dataset_path,
                **metadata,
                "child_runtime_ms": extracted["child_runtime_ms"],
                "cost_usd": 0,
                "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
            }
        except BaseException:
            _remove_uploaded("datasets", [dataset_path, distribution_path])
            _remove_uploaded(ARTIFACT_BUCKET, [path])
            raise


def _find_downloaded_path(value: object, directory: Path) -> Path | None:
    if isinstance(value, str):
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = directory / candidate
        try:
            candidate = candidate.resolve(strict=True)
            candidate.relative_to(directory.resolve())
            return candidate if candidate.is_file() else None
        except (OSError, ValueError):
            return None
    if isinstance(value, dict):
        for key in ("file_path", "path", "local_path"):
            path = value.get(key)
            if isinstance(path, str):
                if found := _find_downloaded_path(path, directory):
                    return found
        for nested in value.values():
            if found := _find_downloaded_path(nested, directory):
                return found
    if isinstance(value, list):
        for nested in value:
            if found := _find_downloaded_path(nested, directory):
                return found
    return None


def _validate_connector_source(source: Path) -> None:
    if source.stat().st_size > MAX_CONNECTOR_SOURCE_BYTES:
        raise ValueError("Connector source exceeds the 50 MB import limit")
    suffix = source.suffix.lower()
    if suffix == ".csv":
        with source.open("rb") as stream:
            rows = sum(
                chunk.count(b"\n")
                for chunk in iter(lambda: stream.read(1024 * 1024), b"")
            )
        if rows > MAX_BATCH_ROWS + 1:
            raise ValueError("Connector import row limit exceeded")
    elif suffix in {".parquet", ".pq"}:
        import pyarrow.parquet as parquet

        if parquet.ParquetFile(source).metadata.num_rows > MAX_BATCH_ROWS:
            raise ValueError("Connector import row limit exceeded")
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(source, read_only=True, data_only=True)
        try:
            if any(
                (sheet.max_row or 0) > MAX_BATCH_ROWS + 1
                for sheet in workbook.worksheets
            ):
                raise ValueError("Connector import row limit exceeded")
        finally:
            workbook.close()


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-composio"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=2,
    memory=4096,
    timeout=900,
    max_containers=2,
)
@reports_remote_completion
def run_composio_command(run: dict) -> dict:
    os.environ.setdefault("COMPOSIO_CACHE_DIR", "/tmp/kusama-composio-cache")
    from composio import Composio
    from kusama.connectors import toolkit_version

    started = perf_counter()
    payload = run["command_payload"]
    connection = (
        _client()
        .table("connections")
        .select("external_account_id,toolkit,status")
        .eq("id", payload["connection_id"])
        .eq("project_id", run["project_id"])
        .eq("provider", "composio")
        .eq("created_by", run["actor_id"])
        .single()
        .execute()
    )
    if not connection.data or connection.data["status"] != "active":
        raise ValueError("Composio connection is not active")
    account_id = connection.data["external_account_id"]
    with TemporaryDirectory() as directory:
        composio = Composio(
            api_key=os.environ["COMPOSIO_API_KEY"],
            dangerously_allow_auto_upload_download_files=True,
            file_download_dir=directory,
        )
        result = composio.tools.execute(
            "GOOGLEDRIVE_DOWNLOAD_FILE",
            version=toolkit_version("googledrive"),
            user_id=run["actor_id"],
            connected_account_id=account_id,
            arguments={"file_id": payload["resource"]},
        )
        if not result.get("successful"):
            raise RuntimeError("Google Drive download failed")
        source = _find_downloaded_path(result.get("data"), Path(directory))
        if source is None:
            raise RuntimeError("Google Drive did not return a downloaded file")
        suffix = source.suffix.lower()
        if source.stat().st_size > MAX_CONNECTOR_SOURCE_BYTES:
            raise ValueError("Connector source exceeds the 50 MB import limit")
        normalized = normalize_connector_source.remote(
            {"source_bytes": source.read_bytes(), "suffix": suffix}
        )
        output = Path(directory) / "connector.parquet"
        output.write_bytes(normalized.pop("normalized_bytes"))
        artifact_path = f"{run['project_id']}/{run['id']}/connector.parquet"
        dataset_path = f"{run['project_id']}/connector/{run['id']}/normalized.parquet"
        distribution_path = dataset_path.rsplit("/", 1)[0] + "/distributions.json"
        try:
            metadata = _store_connector_metadata(
                normalized, dataset_path, Path(directory)
            )
            _upload_to(
                "datasets", dataset_path, output, "application/vnd.apache.parquet"
            )
            artifact = _artifact(
                artifact_path,
                output,
                "analysis_result",
                "application/vnd.apache.parquet",
            )
            return {
                "artifacts": [artifact],
                "row_count": normalized["row_count"],
                "column_count": normalized["column_count"],
                "size_bytes": output.stat().st_size,
                "dataset_storage_path": dataset_path,
                **metadata,
                "child_runtime_ms": normalized["child_runtime_ms"],
                "cost_usd": 0,
                "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
            }
        except BaseException:
            _remove_uploaded("datasets", [dataset_path, distribution_path])
            _remove_uploaded(ARTIFACT_BUCKET, [artifact_path])
            raise


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=1,
    memory=1024,
    timeout=3600,
    max_containers=4,
)
@reports_remote_completion
def run_python_analysis(run: dict) -> dict:
    started = perf_counter()
    payload = run["command_payload"]
    compute = run.get("compute_profile") or {}
    timeout = int(compute.get("timeout_seconds", 120))
    child_timeout = max(30, timeout - 60)
    path = _dataset_path(payload["dataset_version_id"])
    signed = _client().storage.from_("datasets").create_signed_url(
        path, child_timeout + 300
    )
    dataset_url = signed.get("signedURL") if signed else None
    if not dataset_url:
        raise ValueError("Dataset URL is unavailable")
    host = urlparse(dataset_url).hostname
    if not host:
        raise ValueError("Dataset URL is invalid")
    sandbox_image = modal.Image.debian_slim(python_version="3.12").uv_pip_install(
        "duckdb==1.5.4",
        "pandas==3.0.3",
        "pyarrow==20.0.0",
        "plotly==6.9.0",
    )
    wrapper = """
import os
import urllib.request

dataset_path = "/tmp/dataset.parquet"
urllib.request.urlretrieve(os.environ["KUSAMA_DATASET_URL"], dataset_path)
os.environ["KUSAMA_DATASET_PATH"] = dataset_path
exec(compile(os.environ["KUSAMA_ANALYSIS_CODE"], "<kusama-analysis>", "exec"), {})
"""
    gpu = compute.get("gpu", "none")
    gpu_count = int(compute.get("gpu_count", 1))
    child_started = perf_counter()
    sandbox = modal.Sandbox.create(
        "python",
        "-c",
        wrapper,
        app=modal.App.lookup(APP_NAME),
        image=sandbox_image,
        env={
            "KUSAMA_DATASET_URL": dataset_url,
            "KUSAMA_ANALYSIS_CODE": payload["code"],
        },
        timeout=child_timeout,
        cpu=float(compute.get("cpu", 1)),
        memory=int(compute.get("memory_mb", 2048)),
        gpu=None if gpu == "none" else gpu if gpu_count == 1 else f"{gpu}:{gpu_count}",
        outbound_domain_allowlist=[host],
    )
    try:
        register_remote_child_execution(
            run["_remote_completion_token"], sandbox.object_id
        )
    except BaseException:
        sandbox.terminate()
        raise
    try:
        sandbox.wait()
        stdout = sandbox.stdout.read()
        stderr = sandbox.stderr.read()
        if sandbox.returncode != 0:
            raise RuntimeError(f"Python analysis failed: {stderr[-2000:]}")
    finally:
        sandbox.terminate()
    if len(stdout.encode()) > 1024 * 1024:
        raise ValueError("Python analysis output is too large")
    return {
        "artifacts": [],
        "outputs": [
            {
                "position": 0,
                "output_type": "markdown",
                "payload": {
                    "content": stdout or "Analysis completed without text output."
                },
            }
        ],
        "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        "child_runtime_ms": max(0, int((perf_counter() - child_started) * 1000)),
    }


@app.function(
    image=image,
    cpu=2,
    memory=4096,
    timeout=300,
    max_containers=10,
    restrict_modal_access=True,
    _experimental_restrict_output=True,
)
@modal.concurrent(max_inputs=20)
def run_online_inference(request: dict) -> dict:
    import pandas as pd
    from jsonschema import Draft202012Validator

    started = perf_counter()
    rows = request.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > 1000:
        raise ValueError("Prediction payload must contain 1 to 1000 rows")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Every prediction row must be an object")

    input_schema, predictor, model_name = _load_cached_deployment(request)
    validator = Draft202012Validator(input_schema)
    if next((error for row in rows for error in validator.iter_errors(row)), None):
        return {
            "invalid_input": True,
            "latency_ms": max(0, int((perf_counter() - started) * 1000)),
            "aggregate": {"row_count": len(rows), "error": "invalid_input"},
        }

    frame = pd.DataFrame(rows)
    predictions = predictor.predict(frame, model=model_name).tolist()
    probabilities = None
    try:
        probabilities = predictor.predict_proba(frame, model=model_name).to_dict(
            orient="records"
        )
    except AssertionError:
        pass
    latency_ms = max(0, int((perf_counter() - started) * 1000))
    response = {
        "predictions": predictions,
        "probabilities": probabilities,
        "model_version_id": request["model_version_id"],
        "latency_ms": latency_ms,
        "aggregate": {
            "row_count": len(rows),
            "prediction_distribution": {
                str(label): int(count)
                for label, count in pd.Series(predictions)
                .value_counts()
                .head(20)
                .items()
            },
        },
    }
    encoded = json.dumps(response, default=str, separators=(",", ":")).encode()
    if len(encoded) > MAX_INFERENCE_RESPONSE_BYTES:
        response["probabilities"] = None
        encoded = json.dumps(response, default=str, separators=(",", ":")).encode()
    if len(encoded) > MAX_INFERENCE_RESPONSE_BYTES:
        raise ValueError("Prediction response exceeds the gateway response limit")
    return response
