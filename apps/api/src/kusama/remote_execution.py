from __future__ import annotations

import json
import logging
import os
from functools import wraps
from hashlib import sha256
from time import perf_counter
from urllib.request import Request, urlopen

from kusama.resilience import retry_transient
from kusama.store import get_client

logger = logging.getLogger(__name__)
REMOTE_FAILURE_MESSAGE = "Remote execution failed."


def _provenance(run: dict, result: dict) -> dict:
    command = {"type": run["command_type"], "payload": run["command_payload"]}
    return {
        "command": command,
        "command_sha256": sha256(
            json.dumps(command, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "environment": {
            "executor": "modal",
            "application": os.environ.get(
                "KUSAMA_PRODUCT_MODAL_APP_NAME", "kusama-product"
            ),
        },
        "inputs": [
            value
            for key, value in run["command_payload"].items()
            if key.endswith("_id")
        ],
        "outputs": result.get("artifacts", []),
        "run_id": run["id"],
    }


def _finish(
    completion_token: str,
    status: str,
    result: dict | None,
    runtime_ms: int,
    error_message: str | None = None,
) -> None:
    response = retry_transient(
        lambda: get_client()
        .rpc(
            "finish_remote_execution",
            {
                "p_completion_token": completion_token,
                "p_status": status,
                "p_result": result,
                "p_runtime_ms": runtime_ms,
                "p_error_message": error_message,
            },
        )
        .execute()
    )
    if response is None or response.data is not True:
        raise RuntimeError("Remote execution result was rejected")


def _notify(completion_token: str) -> None:
    event_key = os.environ.get("INNGEST_EVENT_KEY")
    if not event_key:
        return
    base = os.environ.get("INNGEST_EVENT_API_BASE", "https://inn.gs").rstrip("/")
    body = json.dumps(
        {
            "id": f"remote:{completion_token}:modal",
            "name": "kusama/remote.completed",
            "data": {"completion_token": completion_token},
        },
        separators=(",", ":"),
    ).encode()
    request = Request(
        f"{base}/e/{event_key}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status >= 300:
                raise RuntimeError(f"Inngest returned HTTP {response.status}")
        get_client().rpc(
            "mark_remote_callback_sent", {"p_completion_token": completion_token}
        ).execute()
    except Exception as error:
        # The Supabase outbox is authoritative; Inngest reconciliation republishes it.
        logger.warning(
            "Unable to publish remote completion callback (%s)",
            type(error).__name__,
        )


def reports_remote_completion(function):
    @wraps(function)
    def wrapped(resource: dict, *args, **kwargs):
        completion_token = resource.get("_remote_completion_token")
        if not completion_token:
            return function(resource, *args, **kwargs)
        started = perf_counter()
        try:
            result = function(resource, *args, **kwargs)
        except BaseException:
            runtime_ms = max(0, int((perf_counter() - started) * 1000))
            _finish(
                completion_token,
                "failed",
                None,
                runtime_ms,
                REMOTE_FAILURE_MESSAGE,
            )
            _notify(completion_token)
            raise
        runtime_ms = result.get("runtime_ms")
        if not isinstance(runtime_ms, int) or runtime_ms < 0:
            runtime_ms = max(0, int((perf_counter() - started) * 1000))
        if resource.get("command_type"):
            result["provenance"] = _provenance(resource, result)
        _finish(completion_token, "succeeded", result, runtime_ms)
        _notify(completion_token)
        return result

    return wrapped
