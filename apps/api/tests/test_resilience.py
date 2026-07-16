from http.client import IncompleteRead
from urllib.error import URLError

import pytest
from httpx import RemoteProtocolError
from postgrest.exceptions import APIError
from supabase_auth.errors import AuthApiError

from kusama.resilience import is_transient_error, retry_transient


@pytest.mark.parametrize(
    "error",
    [
        URLError("connection reset"),
        IncompleteRead(b"partial"),
        RemoteProtocolError("server disconnected"),
        AuthApiError("service unavailable", 503, None),
        AuthApiError("rate limited", 429, None),
        APIError({"code": "40001", "message": "serialization failure"}),
    ],
)
def test_transient_errors_are_retryable(error):
    assert is_transient_error(error)


def test_client_errors_are_not_retryable():
    assert not is_transient_error(AuthApiError("invalid token", 401, "invalid_jwt"))
    assert not is_transient_error(
        APIError({"code": "42501", "message": "permission denied"})
    )


def test_suppressed_transient_context_is_not_retryable():
    try:
        raise URLError("connection reset")
    except URLError:
        try:
            raise ValueError("terminal error") from None
        except ValueError as error:
            assert not is_transient_error(error)


def test_retry_transient_retries_then_returns(monkeypatch):
    attempts = 0

    def operation():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise AuthApiError("service unavailable", 503, None)
        return "ok"

    monkeypatch.setattr(retry_transient.retry, "sleep", lambda _seconds: None)

    assert retry_transient(operation) == "ok"
    assert attempts == 3
