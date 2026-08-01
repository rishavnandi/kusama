from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

import inngest
import modal

from kusama.datasets import query_dataset
from kusama.operations import (
    deliver_pending_compute_usage,
    deliver_pending_notifications,
)
from kusama.product_execution import (
    cancel_modal_execution,
    cancel_remote_execution,
    dispatch_remote_product,
    execute_remote_product,
)
from kusama.run_logs import append_run_log
from kusama.resilience import with_transient_retries
from kusama.store import (
    complete_analysis_run,
    complete_product_run,
    consume_remote_execution,
    cancel_persisted_remote_execution,
    claim_remote_dispatch,
    claim_expired_upload_intents,
    cleanup_failed_run_output,
    cleanup_expired_upload,
    download_normalized,
    fail_run,
    finalize_dataset_ingestion,
    finalize_transform_run,
    get_dataset,
    get_run_for_execution,
    expire_remote_execution,
    list_expired_remote_executions,
    list_pending_dataset_dispatches,
    list_pending_remote_cancellations,
    list_remote_completion_outbox,
    list_run_output_cleanup_outbox,
    list_upload_cleanup_outbox,
    list_pending_run_dispatches,
    mark_dataset_dispatched,
    mark_run_dispatched,
    mark_dataset_ingestion_failed,
    prepare_transform_run,
    prepare_remote_execution,
    record_dataset_ingestion_step,
    register_remote_execution,
    acknowledge_remote_cancellation,
    start_run,
)

DATASET_UPLOADED_EVENT = "kusama/dataset.uploaded"
DATASET_CANCELLED_EVENT = "kusama/dataset.cancelled"
RUN_SUBMITTED_EVENT = "kusama/run.submitted"
RUN_CANCELLED_EVENT = "kusama/run.cancelled"
REMOTE_COMPLETED_EVENT = "kusama/remote.completed"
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


def _remote_token(execution_kind: str, resource_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"kusama:{execution_kind}:{resource_id}"))


async def _dispatch_dataset_ingestion(version_id: str, inngest_run_id: str) -> str:
    timeout = int(PROCESS_TIMEOUT.total_seconds())
    token = _remote_token("dataset.ingestion", version_id)
    await asyncio.to_thread(
        prepare_remote_execution,
        token,
        "dataset.ingestion",
        timeout,
        dataset_version_id=version_id,
    )
    if not await asyncio.to_thread(claim_remote_dispatch, token):
        return token
    function = modal.Function.from_name(
        MODAL_APP_NAME,
        "run_dataset_ingestion",
        environment_name=MODAL_ENVIRONMENT,
    )
    call = await function.spawn.aio(
        {
            "version_id": version_id,
            "inngest_run_id": inngest_run_id,
            "_remote_completion_token": token,
        }
    )
    try:
        await asyncio.to_thread(register_remote_execution, token, call.object_id)
    except BaseException:
        await asyncio.to_thread(call.cancel, terminate_containers=True)
        raise
    return token


async def _dispatch_transform(
    prepared: dict, run_id: str, compute: dict, timeout: int
) -> str:
    token = _remote_token("dataset.transform", run_id)
    await asyncio.to_thread(
        prepare_remote_execution,
        token,
        "dataset.transform",
        timeout,
        run_id=run_id,
    )
    if not await asyncio.to_thread(claim_remote_dispatch, token):
        return token
    function = modal.Function.from_name(
        MODAL_APP_NAME,
        "run_dataset_transform",
        environment_name=MODAL_ENVIRONMENT,
    )
    gpu = compute.get("gpu", "none")
    gpu_count = int(compute.get("gpu_count", 1))
    function = function.with_options(
        cpu=float(compute.get("cpu", 2)),
        memory=int(compute.get("memory_mb", 2048)),
        gpu=None if gpu == "none" else gpu if gpu_count == 1 else f"{gpu}:{gpu_count}",
        timeout=timeout,
    )
    call = await function.spawn.aio({**prepared, "_remote_completion_token": token})
    try:
        await asyncio.to_thread(register_remote_execution, token, call.object_id)
    except BaseException:
        await asyncio.to_thread(call.cancel, terminate_containers=True)
        raise
    return token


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

    if INGESTION_BACKEND == "modal":
        await ctx.step.run(
            "dispatch-modal-ingestion",
            lambda: _dispatch_dataset_ingestion(version_id, run_id),
        )
        return {"version_id": version_id, "status": "processing"}
    if INGESTION_BACKEND != "local":
        raise ValueError("KUSAMA_INGESTION_BACKEND must be 'modal' or 'local'")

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


@inngest_client.create_function(
    fn_id="reconcile-dataset-dispatches",
    name="Reconcile pending dataset dispatches",
    trigger=inngest.TriggerCron(cron="*/1 * * * *"),
    retries=PROCESS_RETRIES,
    concurrency=[inngest.Concurrency(limit=1)],
)
async def reconcile_dataset_dispatches(ctx: inngest.Context) -> dict[str, int]:
    pending = await ctx.step.run(
        "load-pending-datasets",
        lambda: asyncio.to_thread(list_pending_dataset_dispatches),
    )

    async def dispatch(dataset: dict) -> None:
        actor_id = dataset.get("created_by")
        if not actor_id:
            await asyncio.to_thread(
                mark_dataset_ingestion_failed,
                str(dataset["id"]),
                DATASET_FAILURE_MESSAGE,
                "actor_deleted",
            )
            return
        await enqueue_dataset(str(dataset["id"]), str(actor_id))
        await asyncio.to_thread(mark_dataset_dispatched, str(dataset["id"]))

    for dataset in pending:
        await ctx.step.run(
            f"dispatch-{dataset['id']}",
            lambda dataset=dataset: dispatch(dataset),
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
    if INGESTION_BACKEND != "local":
        raise ValueError(f"Unsupported synchronous backend: {INGESTION_BACKEND}")
    from kusama.modal_ingestion import execute_transform_run

    return await asyncio.to_thread(
        execute_transform_run,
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
        if INGESTION_BACKEND == "modal":
            compute = run.get("compute_profile") or {}
            timeout = int(compute.get("timeout_seconds", 600))
            await ctx.step.run(
                "dispatch-transform",
                lambda: _dispatch_transform(prepared, run_id, compute, timeout),
            )
            result_status = "running"
        else:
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
        await ctx.step.run(
            "dispatch-python-analysis", lambda: dispatch_remote_product(run)
        )
        result_status = "running"
    elif run["command_type"] in {
        "training.start",
        "prediction.batch",
        "connector.import",
    }:
        await ctx.step.run(
            "dispatch-product-command", lambda: dispatch_remote_product(run)
        )
        result_status = "running"
    elif run["command_type"] in {
        "model.register",
        "deployment.promote",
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
    message = "Remote compute dispatched" if result_status == "running" else f"Run {result_status}"
    await asyncio.to_thread(append_run_log, run_id, "info", message)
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
    fn_id="complete-remote-execution",
    name="Complete persisted remote execution",
    trigger=inngest.TriggerEvent(event=REMOTE_COMPLETED_EVENT),
    retries=PROCESS_RETRIES,
)
async def complete_remote_execution(ctx: inngest.Context) -> dict[str, str]:
    token = str(ctx.event.data["completion_token"])
    consumed = await ctx.step.run(
        "consume-remote-result",
        lambda: asyncio.to_thread(consume_remote_execution, token),
    )
    if not consumed:
        raise RuntimeError("Remote result is not ready")
    return {"completion_token": token, "status": "completed"}


async def _cancel_persisted_remote(
    *, run_id: str | None = None, dataset_version_id: str | None = None
) -> None:
    execution = await asyncio.to_thread(
        cancel_persisted_remote_execution,
        run_id=run_id,
        dataset_version_id=dataset_version_id,
    )
    if execution:
        await asyncio.to_thread(cancel_modal_execution, execution)
        await asyncio.to_thread(
            acknowledge_remote_cancellation,
            str(execution["completion_token"]),
        )


@inngest_client.create_function(
    fn_id="cancel-persisted-run-compute",
    name="Cancel persisted run compute",
    trigger=inngest.TriggerEvent(event=RUN_CANCELLED_EVENT),
    idempotency="event.id",
    retries=PROCESS_RETRIES,
)
async def cancel_persisted_run_compute(ctx: inngest.Context) -> dict[str, str]:
    run_id = str(ctx.event.data["run_id"])
    await ctx.step.run(
        "cancel-modal-call", lambda: _cancel_persisted_remote(run_id=run_id)
    )
    return {"run_id": run_id, "status": "cancelled"}


@inngest_client.create_function(
    fn_id="cancel-persisted-dataset-compute",
    name="Cancel persisted dataset compute",
    trigger=inngest.TriggerEvent(event=DATASET_CANCELLED_EVENT),
    idempotency="event.id",
    retries=PROCESS_RETRIES,
)
async def cancel_persisted_dataset_compute(ctx: inngest.Context) -> dict[str, str]:
    version_id = str(ctx.event.data["version_id"])
    await ctx.step.run(
        "cancel-modal-call",
        lambda: _cancel_persisted_remote(dataset_version_id=version_id),
    )
    return {"version_id": version_id, "status": "cancelled"}


@inngest_client.create_function(
    fn_id="reconcile-remote-executions",
    name="Reconcile Modal callbacks and timeouts",
    trigger=inngest.TriggerCron(cron="*/1 * * * *"),
    retries=PROCESS_RETRIES,
)
async def reconcile_remote_executions(ctx: inngest.Context) -> dict[str, int]:
    completions = await ctx.step.run(
        "load-completion-outbox",
        lambda: asyncio.to_thread(list_remote_completion_outbox),
    )
    for completion in completions:
        token = str(completion["completion_token"])
        await ctx.step.run(
            f"publish-completion-{token}",
            lambda token=token: inngest_client.send(
                inngest.Event(
                    id=f"remote:{token}:reconcile:{ctx.run_id}",
                    name=REMOTE_COMPLETED_EVENT,
                    data={"completion_token": token},
                )
            ),
        )

    expired = await ctx.step.run(
        "load-expired-executions",
        lambda: asyncio.to_thread(list_expired_remote_executions),
    )
    for item in expired:
        token = str(item["completion_token"])

        async def expire(token: str = token) -> None:
            execution = await asyncio.to_thread(expire_remote_execution, token)
            if execution:
                await asyncio.to_thread(cancel_modal_execution, execution)
                await asyncio.to_thread(acknowledge_remote_cancellation, token)

        await ctx.step.run(f"expire-{token}", expire)

    cancellations = await ctx.step.run(
        "load-pending-cancellations",
        lambda: asyncio.to_thread(list_pending_remote_cancellations),
    )
    for execution in cancellations:
        token = str(execution["completion_token"])

        async def cancel(execution: dict = execution, token: str = token) -> None:
            if execution.get("external_execution_id") or execution.get(
                "child_execution_id"
            ):
                await asyncio.to_thread(cancel_modal_execution, execution)
            if execution.get("can_forget") or execution.get("external_execution_id"):
                acknowledged = await asyncio.to_thread(
                    acknowledge_remote_cancellation, token
                )
                if not acknowledged:
                    raise RuntimeError("Remote cancellation was not acknowledged")

        await ctx.step.run(f"cancel-{token}", cancel)
    return {
        "republished": len(completions),
        "expired": len(expired),
        "cancelled": len(cancellations),
    }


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


@inngest_client.create_function(
    fn_id="cleanup-expired-upload-intents",
    name="Delete abandoned dataset uploads",
    trigger=inngest.TriggerCron(cron="*/5 * * * *"),
    retries=PROCESS_RETRIES,
)
async def cleanup_expired_upload_intents(ctx: inngest.Context) -> dict[str, int]:
    await ctx.step.run(
        "claim-expired-upload-intents",
        lambda: asyncio.to_thread(claim_expired_upload_intents),
    )
    pending = await ctx.step.run(
        "load-upload-cleanup-outbox",
        lambda: asyncio.to_thread(list_upload_cleanup_outbox),
    )
    derived = await ctx.step.run(
        "load-derived-cleanup-outbox",
        lambda: asyncio.to_thread(list_run_output_cleanup_outbox),
    )
    deleted = 0
    failed = 0
    for item in pending:
        version_id = str(item["dataset_version_id"])
        try:
            await ctx.step.run(
                f"delete-expired-upload-{version_id}",
                lambda item=item: asyncio.to_thread(cleanup_expired_upload, item),
            )
            deleted += 1
        except Exception:
            failed += 1
            logger.exception("Unable to clean dataset upload %s", version_id)
    for item in derived:
        run_id = str(item["run_id"])
        try:
            await ctx.step.run(
                f"delete-derived-output-{run_id}",
                lambda item=item: asyncio.to_thread(
                    cleanup_failed_run_output, item
                ),
            )
            deleted += 1
        except Exception:
            failed += 1
            logger.exception("Unable to clean run output %s", run_id)
    return {"deleted": deleted, "failed": failed}


async def run_remote_ingestion_stage(stage: str, version_id: str) -> dict:
    if INGESTION_BACKEND != "local":
        raise ValueError("Synchronous ingestion stages require the local backend")
    from kusama.modal_ingestion import execute_ingestion_stage

    return await asyncio.to_thread(execute_ingestion_stage, stage, version_id)


functions = [
    process_dataset,
    finalize_dataset_failure,
    reconcile_dataset_dispatches,
    reconcile_run_dispatches,
    process_run,
    finalize_run_failure,
    cleanup_cancelled_run,
    complete_remote_execution,
    cancel_persisted_run_compute,
    cancel_persisted_dataset_compute,
    reconcile_remote_executions,
    deliver_run_notifications,
    report_compute_usage,
    cleanup_expired_upload_intents,
]
