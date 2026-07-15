from __future__ import annotations

import asyncio
import logging
import os

import inngest

from kusama.store import mark_dataset_failed, process_dataset_version

DATASET_UPLOADED_EVENT = "kusama/dataset.uploaded"
PROCESS_RETRIES = 3

inngest_client = inngest.Inngest(
    app_id="kusama",
    is_production=bool(
        os.environ.get("INNGEST_SIGNING_KEY")
        or os.environ.get("INNGEST_EVENT_KEY")
    ),
    logger=logging.getLogger("uvicorn.error"),
)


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
        try:
            return await asyncio.to_thread(
                process_dataset_version,
                version_id,
                user_id,
            )
        except Exception as error:
            if ctx.attempt >= PROCESS_RETRIES:
                try:
                    await asyncio.to_thread(mark_dataset_failed, version_id, str(error))
                except Exception:
                    logging.getLogger("uvicorn.error").exception(
                        "Failed to mark dataset version %s as failed",
                        version_id,
                    )
            raise

    await ctx.step.run("normalize-and-profile", process)
    return {"version_id": version_id, "status": "ready"}


async def enqueue_dataset(version_id: str, user_id: str) -> None:
    await inngest_client.send(
        inngest.Event(
            id=version_id,
            name=DATASET_UPLOADED_EVENT,
            data={"version_id": version_id, "user_id": user_id},
        )
    )


functions = [process_dataset]
