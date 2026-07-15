import pytest
from fastapi import HTTPException
from supabase_auth.errors import AuthApiError

from kusama import auth


class FakeAuth:
    def __init__(self, error):
        self.error = error

    def get_user(self, _token):
        raise self.error


class FakeClient:
    def __init__(self, error):
        self.auth = FakeAuth(error)


def test_invalid_token_is_unauthorized(monkeypatch):
    monkeypatch.setattr(
        auth,
        "get_auth_client",
        lambda: FakeClient(AuthApiError("invalid token", 401, "invalid_jwt")),
    )

    with pytest.raises(HTTPException) as raised:
        auth.authenticated_user_id("Bearer invalid")

    assert raised.value.status_code == 401


def test_auth_service_failure_is_not_unauthorized(monkeypatch):
    error = AuthApiError("service unavailable", 503, None)
    monkeypatch.setattr(auth, "get_auth_client", lambda: FakeClient(error))

    with pytest.raises(AuthApiError) as raised:
        auth.authenticated_user_id("Bearer token")

    assert raised.value is error
