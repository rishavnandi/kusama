from __future__ import annotations

import os
from functools import lru_cache
from typing import Annotated

from fastapi import Header, HTTPException, status
from supabase import Client, create_client
from supabase_auth.errors import AuthApiError, AuthInvalidJwtError

from kusama.resilience import with_transient_retries


@lru_cache(maxsize=1)
def get_auth_client() -> Client:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_ANON_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_ANON_KEY must be configured")
    return create_client(url, key)


@with_transient_retries
def _get_user(token: str):
    return get_auth_client().auth.get_user(token)


def authenticated_google_user(
    authorization: Annotated[str | None, Header()] = None,
):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        response = _get_user(token)
        user = response.user if response else None
    except (AuthApiError, AuthInvalidJwtError) as error:
        if not isinstance(error, AuthInvalidJwtError) and error.code not in {
            "bad_jwt",
            "invalid_jwt",
        }:
            raise
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    if not user:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if (user.app_metadata or {}).get("provider") != "google":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Google authentication is required",
        )
    return user


def authenticated_user_id(
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    user = authenticated_google_user(authorization)
    if not (user.app_metadata or {}).get("email_otp_verified"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Email OTP verification is required",
        )
    admin_emails = {
        value.strip().lower()
        for value in os.environ.get("KUSAMA_ADMIN_EMAILS", "").split(",")
        if value.strip()
    }
    admin_enabled = bool(
        user.email
        and user.email_confirmed_at
        and user.email.lower() in admin_emails
    )
    # Import lazily to keep the auth client independent from the service client.
    from kusama.store import reconcile_admin_entitlement

    reconcile_admin_entitlement(str(user.id), admin_enabled)
    return str(user.id)
