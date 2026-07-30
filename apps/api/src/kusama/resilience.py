from __future__ import annotations

import logging
from collections.abc import Callable
from http.client import IncompleteRead
from typing import TypeVar
from urllib.error import URLError

from httpx import TransportError
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")

_TRANSIENT_HTTP_STATUSES = {408, 425, 429}
_TRANSIENT_DATABASE_CODES = {
    "40001",  # serialization_failure
    "40P01",  # deadlock_detected
    "53300",  # too_many_connections
    "55P03",  # lock_not_available
    "57P01",  # admin_shutdown
    "57P02",  # crash_shutdown
    "57P03",  # cannot_connect_now
    "PGRST000",
    "PGRST001",
    "PGRST002",
    "PGRST003",
}
_NETWORK_ERRORS = (
    ConnectionError,
    TimeoutError,
    URLError,
    IncompleteRead,
    TransportError,
)


def is_transient_error(error: BaseException) -> bool:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, _NETWORK_ERRORS):
            return True

        status = getattr(current, "status_code", None) or getattr(
            current, "status", None
        )
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = None
        if status in _TRANSIENT_HTTP_STATUSES or (
            status is not None and 500 <= status < 600
        ):
            return True

        code = str(getattr(current, "code", "") or "")
        if code.startswith("08") or code in _TRANSIENT_DATABASE_CODES:
            return True
        if current.__cause__ is not None:
            current = current.__cause__
        elif not current.__suppress_context__:
            current = current.__context__
        else:
            current = None
    return False


_retry_transient = retry(
    retry=retry_if_exception(is_transient_error),
    stop=stop_after_attempt(3),
    wait=wait_exponential_jitter(initial=0.25, max=2, jitter=0.25),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
with_transient_retries = _retry_transient


@_retry_transient
def retry_transient(operation: Callable[[], T]) -> T:
    return operation()
