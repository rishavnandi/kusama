from __future__ import annotations

import asyncio
import logging
import os

import inngest

from kusama.resilience import with_transient_retries
from kusama.store import mark_dataset_failed, process_dataset_version

DATASET_UPLOADED_EVENT = "kusama/dataset.uploaded"
PROCESS_RETRIES = 3
DATASET_FAILURE_MESSAGE = "Dataset ingestion failed."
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
    logger.error(
        "Dataset ingestion failed for version %s: %s",
        version_id,
        error.get("message", "Unknown ingestion error"),
    )
    await asyncio.to_thread(
        mark_dataset_failed,
        version_id,
        DATASET_FAILURE_MESSAGE,
    )
    return {"version_id": version_id, "status": "failed"}


@inngest_client.create_function(
    fn_id="process-dataset-version",
    name="Process dataset version",
    trigger=inngest.TriggerEvent(event=DATASET_UPLOADED_EVENT),
    idempotency="event.data.version_id",
    retries=PROCESS_RETRIES,
)
async def process_dataset(ctx: inngest.Context) -> dict[str, str]:
    version_id = str(ctx.event.data["version_id"])
    user_id = str(ctx.event.data["user_id"])

    async def process() -> str:
        return await asyncio.to_thread(
            process_dataset_version,
            version_id,
            user_id,
        )

    await ctx.step.run("normalize-and-profile", process)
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
    await inngest_client.send(
        inngest.Event(
            id=version_id,
            name=DATASET_UPLOADED_EVENT,
            data={"version_id": version_id, "user_id": user_id},
        )
    )


functions = [process_dataset, finalize_dataset_failure]
