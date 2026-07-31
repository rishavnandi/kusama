from __future__ import annotations

import json
import logging
import os
import re
import tarfile
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import urlparse

import modal

from kusama.remote_execution import reports_remote_completion
from kusama.store import register_remote_child_execution

APP_NAME = "kusama-product"
ARTIFACT_BUCKET = "artifacts"
MAX_BATCH_ROWS = 1_000_000
MAX_CONNECTOR_SOURCE_BYTES = 50 * 1024 * 1024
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


def _dataset_metadata(source: Path, dataset_path: str) -> dict:
    from kusama.datasets import (
        build_dataset_distributions,
        profile_normalized_dataset,
        sample_dataset,
    )

    profile = profile_normalized_dataset(source).model_dump(mode="json")
    distributions = build_dataset_distributions(source)
    distribution_path = dataset_path.rsplit("/", 1)[0] + "/distributions.json"
    distribution_file = source.with_name("distributions.json")
    distribution_file.write_text(
        json.dumps(distributions, separators=(",", ":")), encoding="utf-8"
    )
    _upload_to("datasets", distribution_path, distribution_file, "application/json")
    profile.update(
        distribution_path=distribution_path,
        distribution_status=distributions["status"],
    )
    return {"profile": profile, "preview": sample_dataset(source)}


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


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-redis"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=4,
    memory=16384,
    timeout=3600,
    max_containers=2,
)
@reports_remote_completion
def train_model(run: dict) -> dict:
    import pandas as pd
    from autogluon.tabular import TabularPredictor

    started = perf_counter()
    payload = run["command_payload"]
    config = payload["config"]
    target = config["target"]
    logs = ["Training worker started"]
    _emit_log(run["id"], logs[-1])
    with TemporaryDirectory() as directory:
        root = Path(directory)
        dataset_file = root / "dataset.parquet"
        model_dir = root / "model"
        _download(
            "datasets", _dataset_path(payload["dataset_version_id"]), dataset_file
        )
        frame = pd.read_parquet(dataset_file)
        logs.append(f"Loaded {len(frame)} rows")
        _emit_log(run["id"], logs[-1])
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
        _emit_log(run["id"], logs[-1])
        leaderboard = predictor.leaderboard(validation_frame, silent=True)
        archive = root / "model.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(model_dir, arcname="model")
        artifact_path = f"{run['project_id']}/{run['id']}/model.tar.gz"
        model_artifact = _artifact(artifact_path, archive, "model", "application/gzip")
        metrics_file = root / "metrics.json"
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
        metrics_artifact = _artifact(
            f"{run['project_id']}/{run['id']}/metrics.json",
            metrics_file,
            "metrics",
            "application/json",
        )
        logs_file = root / "training.jsonl"
        logs_file.write_text(
            "".join(
                json.dumps({"level": "info", "message": line}) + "\n" for line in logs
            ),
            encoding="utf-8",
        )
        logs_artifact = _artifact(
            f"{run['project_id']}/{run['id']}/training.jsonl",
            logs_file,
            "logs",
            "application/x-ndjson",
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
                    "artifact_storage_path": artifact_path,
                    "runtime_ms": int(row.get("fit_time", 0) * 1000),
                }
            )
        return {
            "artifacts": [model_artifact, metrics_artifact, logs_artifact],
            "candidates": candidates,
            "cost_usd": 0,
            "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


def _load_deployment(deployment_id: str, project_id: str, root: Path):
    from autogluon.tabular import TabularPredictor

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
    archive = root / "model.tar.gz"
    _download(ARTIFACT_BUCKET, model["artifacts"]["storage_path"], archive)
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(root, filter="data")
    model_name = model["experiment_candidates"]["metrics"].get("predictor_model")
    return response.data, TabularPredictor.load(str(root / "model")), model_name


def _load_cached_deployment(deployment_id: str):
    from autogluon.tabular import TabularPredictor

    response = (
        _client()
        .table("deployments")
        .select(
            "id,project_id,active_model_version_id,"
            "model_versions(input_schema,model_artifact_id,"
            "experiment_candidates(metrics),artifacts(storage_path))"
        )
        .eq("id", deployment_id)
        .eq("status", "active")
        .single()
        .execute()
    )
    if not response.data or not response.data["active_model_version_id"]:
        raise ValueError("Deployment is not active")
    version_id = response.data["active_model_version_id"]
    if version_id not in _MODEL_CACHE:
        root = Path("/tmp/kusama-model-cache") / version_id
        root.mkdir(parents=True, exist_ok=True)
        model_dir = root / "model"
        if not model_dir.exists():
            archive = root / "model.tar.gz"
            _download(
                ARTIFACT_BUCKET,
                response.data["model_versions"]["artifacts"]["storage_path"],
                archive,
            )
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(root, filter="data")
        _MODEL_CACHE.clear()
        _MODEL_CACHE[version_id] = TabularPredictor.load(str(model_dir))
    model = response.data["model_versions"]
    model_name = model["experiment_candidates"]["metrics"].get("predictor_model")
    return response.data, _MODEL_CACHE[version_id], model_name


@app.function(
    image=image,
    secrets=[
        modal.Secret.from_name("kusama-supabase"),
        modal.Secret.from_name("kusama-inngest"),
    ],
    cpu=2,
    memory=8192,
    timeout=1800,
    max_containers=4,
)
@reports_remote_completion
def run_batch_prediction(run: dict) -> dict:
    import pandas as pd

    started = perf_counter()
    payload = run["command_payload"]
    with TemporaryDirectory() as directory:
        root = Path(directory)
        deployment, predictor, model_name = _load_deployment(
            payload["deployment_id"], run["project_id"], root
        )
        source = root / "input.parquet"
        output = root / "predictions.parquet"
        _download("datasets", _dataset_path(payload["dataset_version_id"]), source)
        frame = pd.read_parquet(source)
        if len(frame) > MAX_BATCH_ROWS:
            raise ValueError("Batch prediction row limit exceeded")
        predictions = predictor.predict(frame, model=model_name)
        result = frame.copy()
        result["prediction"] = predictions
        try:
            probabilities = predictor.predict_proba(frame, model=model_name)
            for column in probabilities.columns:
                result[f"probability_{column}"] = probabilities[column]
        except AssertionError:
            pass
        result.to_parquet(output, index=False)
        path = f"{run['project_id']}/{run['id']}/predictions.parquet"
        artifact = _artifact(
            path, output, "prediction_output", "application/vnd.apache.parquet"
        )
        dataset_path = f"{run['project_id']}/batch/{run['id']}/normalized.parquet"
        _upload_to("datasets", dataset_path, output, "application/vnd.apache.parquet")
        return {
            "artifacts": [artifact],
            "artifact_storage_path": path,
            "deployment_id": deployment["id"],
            "row_count": len(result),
            "column_count": len(result.columns),
            "size_bytes": output.stat().st_size,
            "dataset_storage_path": dataset_path,
            **_dataset_metadata(output, dataset_path),
            "cost_usd": 0,
            "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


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
    import pandas as pd
    import psycopg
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
    with TemporaryDirectory() as directory, psycopg.connect(dsn) as connection:
        output = Path(directory) / "connector.parquet"
        frame = pd.read_sql_query(
            f'SELECT * FROM "{resource.split(".")[0]}"."{resource.split(".")[1]}" '
            f"LIMIT {MAX_BATCH_ROWS + 1}",
            connection,
        )
        if len(frame) > MAX_BATCH_ROWS:
            raise ValueError("Connector import row limit exceeded")
        frame.to_parquet(output, index=False)
        path = f"{run['project_id']}/{run['id']}/connector.parquet"
        dataset_path = f"{run['project_id']}/connector/{run['id']}/normalized.parquet"
        _upload_to("datasets", dataset_path, output, "application/vnd.apache.parquet")
        return {
            "artifacts": [
                _artifact(
                    path, output, "analysis_result", "application/vnd.apache.parquet"
                )
            ],
            "row_count": len(frame),
            "column_count": len(frame.columns),
            "size_bytes": output.stat().st_size,
            "dataset_storage_path": dataset_path,
            **_dataset_metadata(output, dataset_path),
            "cost_usd": 0,
            "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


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
    import pandas as pd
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
        if run["command_type"] == "connector.action":
            from kusama.connector_execution import _best_model_email

            if payload.get("action") not in {"email_analysis", "email_model_metrics"}:
                raise ValueError("Unsupported connector action")
            subject = payload.get("subject")
            body = payload.get("body")
            output_message = "Analysis email sent."
            if payload.get("action") == "email_model_metrics":
                studio = (
                    _client()
                    .rpc(
                        "get_product_studio",
                        {
                            "p_user_id": run["actor_id"],
                            "p_project_id": run["project_id"],
                        },
                    )
                    .execute()
                    .data
                )
                body, output_message = _best_model_email(studio or {})
                subject = "Kusama best model metrics"
            if not subject or not body:
                raise ValueError("Email content is unavailable")
            result = composio.tools.execute(
                "GMAIL_SEND_EMAIL",
                version=toolkit_version("gmail"),
                user_id=run["actor_id"],
                connected_account_id=account_id,
                arguments={
                    "recipient_email": payload["recipient_email"],
                    "subject": subject,
                    "body": body,
                    "is_html": False,
                },
            )
            if not result.get("successful"):
                raise RuntimeError("Email delivery failed")
            return {
                "artifacts": [],
                "outputs": [
                    {
                        "position": 0,
                        "output_type": "markdown",
                        "payload": {"content": output_message},
                    }
                ],
                "cost_usd": 0,
            }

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
        _validate_connector_source(source)
        suffix = source.suffix.lower()
        if suffix == ".csv":
            frame = pd.read_csv(source)
        elif suffix in {".parquet", ".pq"}:
            frame = pd.read_parquet(source)
        elif suffix == ".xlsx":
            frame = pd.read_excel(source)
        else:
            raise ValueError("Drive import supports CSV, Parquet, and Excel files")
        if len(frame) > MAX_BATCH_ROWS:
            raise ValueError("Connector import row limit exceeded")
        output = Path(directory) / "connector.parquet"
        frame.to_parquet(output, index=False)
        artifact_path = f"{run['project_id']}/{run['id']}/connector.parquet"
        dataset_path = f"{run['project_id']}/connector/{run['id']}/normalized.parquet"
        _upload_to("datasets", dataset_path, output, "application/vnd.apache.parquet")
        return {
            "artifacts": [
                _artifact(
                    artifact_path,
                    output,
                    "analysis_result",
                    "application/vnd.apache.parquet",
                )
            ],
            "row_count": len(frame),
            "column_count": len(frame.columns),
            "size_bytes": output.stat().st_size,
            "dataset_storage_path": dataset_path,
            **_dataset_metadata(output, dataset_path),
            "cost_usd": 0,
            "runtime_ms": max(0, int((perf_counter() - started) * 1000)),
        }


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
    path = _dataset_path(payload["dataset_version_id"])
    signed = _client().storage.from_("datasets").create_signed_url(path, timeout + 300)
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
        timeout=timeout,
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
    }


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("kusama-supabase")],
    cpu=2,
    memory=4096,
    timeout=300,
    max_containers=10,
)
@modal.concurrent(max_inputs=20)
@modal.asgi_app()
def inference_app():
    import pandas as pd
    from fastapi import FastAPI, Header, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    from jsonschema import Draft202012Validator
    from postgrest.exceptions import APIError

    api = FastAPI(title="Kusama inference")
    allowed_origin = os.environ.get("KUSAMA_INFERENCE_ALLOWED_ORIGIN", "*")
    api.add_middleware(
        CORSMiddleware,
        allow_origins=[allowed_origin],
        allow_credentials=False,
        allow_methods=["POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @api.post("/predict/{deployment_id}")
    def predict(deployment_id: str, rows: list[dict], authorization: str = Header()):
        started = perf_counter()
        event_id = None
        schema_valid = False
        key = authorization.removeprefix("Bearer ").strip()
        key_hash = sha256(key.encode()).hexdigest()
        key_response = (
            _client()
            .table("prediction_api_keys")
            .select("id,deployment_id,revoked_at,expires_at,rate_limit_per_minute")
            .eq("key_hash", key_hash)
            .eq("deployment_id", deployment_id)
            .is_("revoked_at", "null")
            .maybe_single()
            .execute()
        )
        if not key_response.data:
            raise HTTPException(401, "Invalid prediction credential")
        expires_at = key_response.data.get("expires_at")
        if expires_at and datetime.fromisoformat(
            expires_at.replace("Z", "+00:00")
        ) <= datetime.now(timezone.utc):
            raise HTTPException(401, "Prediction credential expired")
        if not rows or len(rows) > 1000:
            raise HTTPException(400, "Prediction payload must contain 1 to 1000 rows")
        try:
            try:
                reservation = (
                    _client()
                    .rpc(
                        "reserve_prediction_request",
                        {"p_key_id": key_response.data["id"]},
                    )
                    .execute()
                )
                event_id = reservation.data
            except APIError as error:
                if error.code == "P0001":
                    raise HTTPException(
                        429, "Prediction rate limit exceeded"
                    ) from error
                if error.code == "22023":
                    raise HTTPException(409, "Deployment is not active") from error
                if error.code == "42501":
                    raise HTTPException(
                        401, "Prediction credential is unavailable"
                    ) from error
                raise

            deployment, predictor, model_name = _load_cached_deployment(deployment_id)
            input_schema = deployment["model_versions"]["input_schema"]
            validator = Draft202012Validator(input_schema)
            validation_error = next(
                (error for row in rows for error in validator.iter_errors(row)),
                None,
            )
            if validation_error is not None:
                raise HTTPException(
                    422, "Prediction input is incompatible with the deployed model"
                )
            schema_valid = True
            frame = pd.DataFrame(rows)
            predictions = predictor.predict(frame, model=model_name).tolist()
            probabilities = None
            try:
                probabilities = predictor.predict_proba(
                    frame, model=model_name
                ).to_dict(orient="records")
            except AssertionError:
                pass
            latency_ms = int((perf_counter() - started) * 1000)
            _client().table("prediction_events").update(
                {
                    "status": "succeeded",
                    "latency_ms": latency_ms,
                    "schema_valid": True,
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
            ).eq("id", event_id).execute()
            return {
                "predictions": predictions,
                "probabilities": probabilities,
                "model_version_id": deployment["active_model_version_id"],
                "latency_ms": latency_ms,
            }
        except HTTPException as error:
            if event_id is not None:
                try:
                    _client().table("prediction_events").update(
                        {
                            "latency_ms": int((perf_counter() - started) * 1000),
                            "schema_valid": schema_valid,
                            "aggregate": {
                                "row_count": len(rows),
                                "error": "invalid_input"
                                if error.status_code == 422
                                else "request_failed",
                            },
                        }
                    ).eq("id", event_id).execute()
                except Exception:
                    logger.exception(
                        "Unable to record failed prediction event %s", event_id
                    )
            raise
        except Exception:
            if event_id is not None:
                try:
                    _client().table("prediction_events").update(
                        {
                            "latency_ms": int((perf_counter() - started) * 1000),
                            "schema_valid": schema_valid,
                            "aggregate": {
                                "row_count": len(rows),
                                "error": "internal_error",
                            },
                        }
                    ).eq("id", event_id).execute()
                except Exception:
                    logger.exception(
                        "Unable to record failed prediction event %s", event_id
                    )
            raise

    return api
