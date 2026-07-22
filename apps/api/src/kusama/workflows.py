from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta

import inngest
import modal

from kusama.datasets import query_dataset
from kusama.operations import (
    deliver_pending_compute_usage,
    deliver_pending_notifications,
)
from kusama.product_execution import (
    cancel_remote_execution,
    execute_python_analysis,
    execute_remote_product,
)
from kusama.run_logs import append_run_log
from kusama.resilience import with_transient_retries
from kusama.store import (
    complete_analysis_run,
    complete_product_run,
    download_normalized,
    fail_run,
    finalize_dataset_ingestion,
    finalize_transform_run,
    get_dataset,
    get_run_for_execution,
    list_pending_run_dispatches,
    mark_run_dispatched,
    mark_dataset_ingestion_failed,
    prepare_transform_run,
    record_dataset_ingestion_step,
    start_run,
)

DATASET_UPLOADED_EVENT = "kusama/dataset.uploaded"
DATASET_CANCELLED_EVENT = "kusama/dataset.cancelled"
RUN_SUBMITTED_EVENT = "kusama/run.submitted"
RUN_CANCELLED_EVENT = "kusama/run.cancelled"
PROCESS_RETRIES = 3
PROCESS_TIMEOUT = timedelta(minutes=20)
# Modal enforces each account-selected runtime. The durable workflow gets a
# small cleanup margin beyond the longest supported run.
RUN_TIMEOUT = timedelta(minutes=65)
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


@with_transient_retries
async def enqueue_run(run_id: str, user_id: str, project_id: str) -> None:
    await inngest_client.send(
        inngest.Event(
            id=run_id,
            name=RUN_SUBMITTED_EVENT,
            data={"run_id": run_id, "user_id": user_id, "project_id": project_id},
        )
    )


@with_transient_retries
async def enqueue_run_cancellation(run_id: str, user_id: str) -> None:
    await inngest_client.send(
        inngest.Event(
            id=f"{run_id}:cancel",
            name=RUN_CANCELLED_EVENT,
            data={"run_id": run_id, "user_id": user_id},
        )
    )


@inngest_client.create_function(
    fn_id="reconcile-run-dispatches",
    name="Reconcile pending run dispatches",
    trigger=inngest.TriggerCron(cron="*/1 * * * *"),
    retries=PROCESS_RETRIES,
)
async def reconcile_run_dispatches(ctx: inngest.Context) -> dict[str, int]:
    pending = await ctx.step.run(
        "load-pending-runs",
        lambda: asyncio.to_thread(list_pending_run_dispatches),
    )

    async def dispatch(run: dict) -> None:
        if not run.get("actor_id"):
            await asyncio.to_thread(
                fail_run,
                str(run["id"]),
                "actor_deleted",
                "Run actor is no longer available.",
            )
            return
        await enqueue_run(str(run["id"]), str(run["actor_id"]), str(run["project_id"]))
        await asyncio.to_thread(mark_run_dispatched, str(run["id"]))

    for run in pending:
        await ctx.step.run(
            f"dispatch-{run['id']}",
            lambda run=run: dispatch(run),
        )
    return {"dispatched": len(pending)}


def execute_analysis_run(run: dict, user_id: str) -> None:
    payload = run["command_payload"]
    with download_normalized(payload["dataset_version_id"], user_id) as normalized:
        result = query_dataset(normalized.name, payload["sql"])
    complete_analysis_run(
        run["id"], result.columns, result.rows, truncated=result.truncated
    )


async def run_remote_transform(prepared: dict) -> dict:
    if INGESTION_BACKEND == "local":
        from kusama.modal_ingestion import execute_transform_run

        return await asyncio.to_thread(
            execute_transform_run,
            prepared["source_version_id"],
            prepared["output_version_id"],
            prepared["sql"],
        )
    if INGESTION_BACKEND != "modal":
        raise ValueError(f"Unsupported ingestion backend: {INGESTION_BACKEND}")
    function = modal.Function.from_name(
        MODAL_APP_NAME,
        "run_dataset_transform",
        environment_name=MODAL_ENVIRONMENT,
    )
    return await function.remote.aio(
        prepared["source_version_id"],
        prepared["output_version_id"],
        prepared["sql"],
    )


@inngest_client.create_function(
    fn_id="execute-run",
    name="Execute durable run",
    trigger=inngest.TriggerEvent(event=RUN_SUBMITTED_EVENT),
    idempotency="event.data.run_id",
    concurrency=[inngest.Concurrency(limit=4, key="event.data.project_id")],
    timeouts=inngest.Timeouts(finish=RUN_TIMEOUT),
    retries=PROCESS_RETRIES,
    cancel=[
        inngest.Cancel(
            event=RUN_CANCELLED_EVENT,
            if_exp="event.data.run_id == async.data.run_id",
        )
    ],
)
async def process_run(ctx: inngest.Context) -> dict[str, str]:
    run_id = str(ctx.event.data["run_id"])
    user_id = str(ctx.event.data["user_id"])
    run = await ctx.step.run(
        "load-run",
        lambda: asyncio.to_thread(get_run_for_execution, run_id, user_id),
    )
    await asyncio.to_thread(append_run_log, run_id, "info", "Run accepted")
    await ctx.step.run("start-run", lambda: asyncio.to_thread(start_run, run_id))
    await asyncio.to_thread(append_run_log, run_id, "info", "Execution started")
    result_status = "succeeded"
    if run["command_type"] == "analysis.sql":
        await ctx.step.run(
            "execute-analysis",
            lambda: asyncio.to_thread(execute_analysis_run, run, user_id),
        )
    elif run["command_type"] == "dataset.transform":
        prepared = await ctx.step.run(
            "prepare-transform",
            lambda: asyncio.to_thread(prepare_transform_run, run_id),
        )
        result = await ctx.step.run(
            "execute-transform", lambda: run_remote_transform(prepared)
        )
        await ctx.step.run(
            "finalize-transform",
            lambda: asyncio.to_thread(
                finalize_transform_run,
                run_id,
                result["profile"],
                result["preview"],
            ),
        )
    elif run["command_type"] == "analysis.python":
        result = await ctx.step.run(
            "execute-python-analysis",
            lambda: asyncio.to_thread(execute_python_analysis, run, user_id),
        )
        await ctx.step.run(
            "complete-python-analysis",
            lambda: asyncio.to_thread(complete_product_run, run_id, result),
        )
    elif run["command_type"] in {
        "training.start",
        "model.register",
        "deployment.promote",
        "prediction.batch",
        "connector.import",
        "connector.action",
    }:
        result = await ctx.step.run(
            "execute-product-command", lambda: execute_remote_product(run)
        )
        await ctx.step.run(
            "complete-product-command",
            lambda: asyncio.to_thread(complete_product_run, run_id, result),
        )
    else:
        await ctx.step.run(
            "reject-command",
            lambda: asyncio.to_thread(
                fail_run,
                run_id,
                "unsupported",
                "Run command is not supported.",
            ),
        )
        result_status = "failed"
    await asyncio.to_thread(append_run_log, run_id, "info", f"Run {result_status}")
    return {"run_id": run_id, "status": result_status}


async def _finalize_run_failure(ctx: inngest.Context) -> dict[str, str]:
    failure = ctx.event.data
    run_id = str(failure["event"]["data"]["run_id"])
    error = failure.get("error", {})
    logger.error(
        "Durable run %s failed: %s",
        run_id,
        error.get("message", "Unknown run error"),
    )
    await asyncio.to_thread(fail_run, run_id, "internal", "Run execution failed.")
    return {"run_id": run_id, "status": "failed"}


finalize_run_failure = inngest_client.create_function(
    fn_id="finalize-run-failure",
    name="Finalize failed durable run",
    trigger=inngest.TriggerEvent(
        event="inngest/function.failed",
        expression=f"event.data.function_id == '{process_run.id}'",
    ),
    idempotency="event.id",
    retries=PROCESS_RETRIES,
)(_finalize_run_failure)


async def _cleanup_cancelled_run(ctx: inngest.Context) -> dict[str, str]:
    original = ctx.event.data.get("event", {})
    run_id = str(original.get("data", {}).get("run_id", ""))
    user_id = str(original.get("data", {}).get("user_id", ""))
    if not run_id or not user_id:
        return {"run_id": run_id, "status": "ignored"}
    run = await asyncio.to_thread(get_run_for_execution, run_id, user_id)
    await asyncio.to_thread(cancel_remote_execution, run)
    return {"run_id": run_id, "status": "cancelled"}


cleanup_cancelled_run = inngest_client.create_function(
    fn_id="cleanup-cancelled-run",
    name="Terminate cancelled run compute",
    trigger=inngest.TriggerEvent(
        event="inngest/function.cancelled",
        expression=f"event.data.function_id == '{process_run.id}'",
    ),
    idempotency="event.id",
    retries=PROCESS_RETRIES,
)(_cleanup_cancelled_run)


@inngest_client.create_function(
    fn_id="deliver-run-notifications",
    name="Deliver run notifications",
    trigger=inngest.TriggerCron(cron="*/2 * * * *"),
    retries=PROCESS_RETRIES,
)
async def deliver_run_notifications(ctx: inngest.Context) -> dict[str, int]:
    delivered = await ctx.step.run(
        "deliver-outbox",
        lambda: asyncio.to_thread(deliver_pending_notifications),
    )
    return {"delivered": delivered}


@inngest_client.create_function(
    fn_id="report-compute-usage",
    name="Report metered compute usage",
    trigger=inngest.TriggerCron(cron="*/2 * * * *"),
    retries=PROCESS_RETRIES,
)
async def report_compute_usage(ctx: inngest.Context) -> dict[str, int]:
    delivered = await ctx.step.run(
        "deliver-meter-events",
        lambda: asyncio.to_thread(deliver_pending_compute_usage),
    )
    return {"delivered": delivered}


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


functions = [
    process_dataset,
    finalize_dataset_failure,
    reconcile_run_dispatches,
    process_run,
    finalize_run_failure,
    cleanup_cancelled_run,
    deliver_run_notifications,
    report_compute_usage,
]
