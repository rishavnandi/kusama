from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta

import inngest
import modal

from kusama.resilience import with_transient_retries
from kusama.store import (
    finalize_dataset_ingestion,
    get_dataset,
    mark_dataset_ingestion_failed,
    record_dataset_ingestion_step,
)

DATASET_UPLOADED_EVENT = "kusama/dataset.uploaded"
DATASET_CANCELLED_EVENT = "kusama/dataset.cancelled"
PROCESS_RETRIES = 3
PROCESS_TIMEOUT = timedelta(minutes=20)
WORKSPACE_CONCURRENCY = int(os.environ.get("KUSAMA_INGESTION_CONCURRENCY", "2"))
MODAL_APP_NAME = os.environ.get("KUSAMA_MODAL_APP_NAME", "kusama-ingestion")
MODAL_ENVIRONMENT = os.environ.get("MODAL_ENVIRONMENT")
INGESTION_BACKEND = os.environ.get("KUSAMA_INGESTION_BACKEND", "modal")
DATASET_FAILURE_MESSAGE = "Dataset ingestion failed."
FAILURE_MESSAGES = {
    "validation_columns": "Dataset has too many columns to process.",
    "source_changed": "Dataset changed during ingestion. Please upload it again.",
    "metadata_limit": "Dataset metadata is too large to process.",
}
logger = logging.getLogger("uvicorn.error")

inngest_client = inngest.Inngest(
    app_id="kusama",
    is_production=bool(
        os.environ.get("INNGEST_SIGNING_KEY") or os.environ.get("INNGEST_EVENT_KEY")
    ),
    logger=logger,
)


async def _finalize_dataset_failure(ctx: inngest.Context) -> dict[str, str]:
    failure = ctx.event.data
    original_event = failure["event"]
    version_id = str(original_event["data"]["version_id"])
    error = failure.get("error", {})
    raw_message = str(error.get("message", "Unknown ingestion error"))
    logger.error(
        "Dataset ingestion failed for version %s: %s",
        version_id,
        raw_message,
    )
    failure_code = "internal"
    if "too many columns" in raw_message:
        failure_code = "validation_columns"
    elif "changed after validation" in raw_message:
        failure_code = "source_changed"
    elif "metadata limit" in raw_message:
        failure_code = "metadata_limit"
    await asyncio.to_thread(
        mark_dataset_ingestion_failed,
        version_id,
        FAILURE_MESSAGES.get(failure_code, DATASET_FAILURE_MESSAGE),
        failure_code,
    )
    return {"version_id": version_id, "status": "failed"}


@inngest_client.create_function(
    fn_id="process-dataset-version",
    name="Process dataset version",
    trigger=inngest.TriggerEvent(event=DATASET_UPLOADED_EVENT),
    idempotency="event.data.version_id",
    concurrency=[
        inngest.Concurrency(
            limit=WORKSPACE_CONCURRENCY,
            key="event.data.workspace_id",
        )
    ],
    cancel=[
        inngest.Cancel(
            event=DATASET_CANCELLED_EVENT,
            if_exp="event.data.version_id == async.data.version_id",
        )
    ],
    timeouts=inngest.Timeouts(finish=PROCESS_TIMEOUT),
    retries=PROCESS_RETRIES,
)
async def process_dataset(ctx: inngest.Context) -> dict[str, str]:
    version_id = str(ctx.event.data["version_id"])
    run_id = str(ctx.run_id)

    async def remote_stage(
        stage: str,
        step: str,
        started: int,
        completed: int,
    ) -> dict:
        await asyncio.to_thread(
            record_dataset_ingestion_step,
            version_id,
            step,
            started,
            run_id=run_id if stage == "validate" else None,
        )
        result = await run_remote_ingestion_stage(stage, version_id)
        details = (
            {"source_checksum": str(result["source_checksum"])}
            if stage == "validate"
            else {}
        )
        await asyncio.to_thread(
            record_dataset_ingestion_step,
            version_id,
            step,
            completed,
            **details,
        )
        return result

    await ctx.step.run(
        "validate-source",
        lambda: remote_stage("validate", "validating", 10, 20),
    )
    await ctx.step.run(
        "normalize-source",
        lambda: remote_stage("normalize", "normalizing", 25, 45),
    )
    profile = await ctx.step.run(
        "profile-dataset",
        lambda: remote_stage("profile", "profiling", 50, 75),
    )
    sample = await ctx.step.run(
        "sample-dataset",
        lambda: remote_stage("sample", "sampling", 80, 90),
    )

    def finalize() -> None:
        try:
            record_dataset_ingestion_step(version_id, "finalizing", 95)
        except ValueError:
            # The transactional RPC below is the idempotency boundary. If its
            # prior response was lost, the row is already ready and this
            # progress write legitimately no longer applies.
            pass
        finalize_dataset_ingestion(version_id, profile, sample["preview"])

    await ctx.step.run("finalize-dataset", finalize)
    return {"version_id": version_id, "status": "ready"}


finalize_dataset_failure = inngest_client.create_function(
    fn_id="finalize-dataset-failure",
    name="Finalize failed dataset ingestion",
    trigger=inngest.TriggerEvent(
        event="inngest/function.failed",
        expression=f"event.data.function_id == '{process_dataset.id}'",
    ),
    idempotency="event.id",
    retries=PROCESS_RETRIES,
)(_finalize_dataset_failure)


@with_transient_retries
async def enqueue_dataset(version_id: str, user_id: str) -> None:
    dataset = await asyncio.to_thread(get_dataset, version_id, user_id)
    workspace_id = str(dataset["source_path"]).split("/", 1)[0]
    await inngest_client.send(
        inngest.Event(
            id=version_id,
            name=DATASET_UPLOADED_EVENT,
            data={
                "version_id": version_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
            },
        )
    )


@with_transient_retries
async def enqueue_dataset_cancellation(version_id: str, user_id: str) -> None:
    await inngest_client.send(
        inngest.Event(
            id=f"{version_id}:cancel",
            name=DATASET_CANCELLED_EVENT,
            data={"version_id": version_id, "user_id": user_id},
        )
    )


async def run_remote_ingestion_stage(stage: str, version_id: str) -> dict:
    if INGESTION_BACKEND == "local":
        from kusama.modal_ingestion import execute_ingestion_stage

        return await asyncio.to_thread(execute_ingestion_stage, stage, version_id)
    if INGESTION_BACKEND != "modal":
        raise ValueError("KUSAMA_INGESTION_BACKEND must be 'modal' or 'local'")
    function = modal.Function.from_name(
        MODAL_APP_NAME,
        "run_ingestion_stage",
        environment_name=MODAL_ENVIRONMENT,
    )
    return await function.remote.aio(stage, version_id)


functions = [process_dataset, finalize_dataset_failure]
