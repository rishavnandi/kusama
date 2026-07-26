from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from supabase_auth.errors import AuthApiError

from kusama import auth, store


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


def test_admin_allowlist_provisions_unlimited_entitlement(monkeypatch):
    reconciled = []
    monkeypatch.setenv("KUSAMA_ADMIN_EMAILS", "owner@example.com")
    monkeypatch.setattr(
        auth,
        "_get_user",
        lambda _token: SimpleNamespace(
            user=SimpleNamespace(
                id="user-1",
                email="OWNER@example.com",
                email_confirmed_at="2026-07-23T00:00:00Z",
                app_metadata={
                    "provider": "google",
                    "email_otp_verified": True,
                },
            )
        ),
    )
    monkeypatch.setattr(
        store,
        "reconcile_admin_entitlement",
        lambda user_id, enabled: reconciled.append((user_id, enabled)),
    )

    assert auth.authenticated_user_id("Bearer token") == "user-1"
    assert reconciled == [("user-1", True)]


def test_admin_allowlist_removal_revokes_override(monkeypatch):
    reconciled = []
    monkeypatch.setenv("KUSAMA_ADMIN_EMAILS", "another@example.com")
    monkeypatch.setattr(
        auth,
        "_get_user",
        lambda _token: SimpleNamespace(
            user=SimpleNamespace(
                id="user-1",
                email="owner@example.com",
                email_confirmed_at="2026-07-23T00:00:00Z",
                app_metadata={
                    "provider": "google",
                    "email_otp_verified": True,
                },
            )
        ),
    )
    monkeypatch.setattr(
        store,
        "reconcile_admin_entitlement",
        lambda user_id, enabled: reconciled.append((user_id, enabled)),
    )

    assert auth.authenticated_user_id("Bearer token") == "user-1"
    assert reconciled == [("user-1", False)]


def test_non_google_session_is_forbidden(monkeypatch):
    monkeypatch.setattr(
        auth,
        "_get_user",
        lambda _token: SimpleNamespace(
            user=SimpleNamespace(
                id="user-1",
                app_metadata={"provider": "email"},
            )
        ),
    )

    with pytest.raises(HTTPException) as raised:
        auth.authenticated_user_id("Bearer token")

    assert raised.value.status_code == 403


def test_google_session_without_email_otp_is_forbidden(monkeypatch):
    monkeypatch.setattr(
        auth,
        "_get_user",
        lambda _token: SimpleNamespace(
            user=SimpleNamespace(
                id="user-1",
                app_metadata={"provider": "google"},
            )
        ),
    )

    with pytest.raises(HTTPException) as raised:
        auth.authenticated_user_id("Bearer token")

    assert raised.value.status_code == 403
