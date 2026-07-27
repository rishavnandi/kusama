from __future__ import annotations

import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import resend
from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field

from kusama.auth import authenticated_google_user
from kusama.store import get_client

router = APIRouter()
logger = logging.getLogger("uvicorn.error")


class EmailOtpRequest(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


def _email_otp_hash(user_id: str, code: str) -> str:
    secret = os.environ.get("KUSAMA_OTP_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Email verification is unavailable")
    return hmac.new(
        secret.encode(),
        f"{user_id}:{code}".encode(),
        "sha256",
    ).hexdigest()


def _mark_verified(user) -> None:
    get_client().auth.admin.update_user_by_id(
        str(user.id),
        {
            "app_metadata": {
                **(user.app_metadata or {}),
                "email_otp_verified": True,
            }
        },
    )


@router.post("/auth/email-verification/send")
def send_email_verification(
    user=Depends(authenticated_google_user),
) -> dict:
    if (user.app_metadata or {}).get("email_otp_verified"):
        return {"status": "verified"}
    if not user.email or not user.email_confirmed_at:
        raise HTTPException(403, "A verified Google email is required")
    if not resend.api_key:
        raise HTTPException(503, "Email verification is unavailable")

    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    code_hash = _email_otp_hash(str(user.id), code)
    try:
        issuance = (
            get_client()
            .rpc(
                "issue_account_email_otp",
                {
                    "p_user_id": str(user.id),
                    "p_code_hash": code_hash,
                    "p_expires_at": expires_at.isoformat(),
                },
            )
            .execute()
        )
    except APIError as error:
        if error.code == "P0001":
            raise HTTPException(429, "Wait before requesting another code") from error
        raise
    if issuance.data == "verified":
        _mark_verified(user)
        return {"status": "verified"}
    if issuance.data != "issued":
        raise HTTPException(503, "Email verification is unavailable")

    try:
        resend.Emails.send(
            params={
                "from": os.environ.get(
                    "KUSAMA_EMAIL_FROM", "Kusama <onboarding@resend.dev>"
                ),
                "to": [user.email],
                "subject": "Verify your Kusama account",
                "html": (
                    "<p>Enter this code to finish creating your Kusama account:</p>"
                    f'<p style="font-size:24px;letter-spacing:6px"><strong>{code}</strong></p>'
                    "<p>This code expires in 10 minutes.</p>"
                ),
            },
            options={
                "idempotency_key": (
                    f"email-verification/{user.id}/{int(expires_at.timestamp())}"
                )
            },
        )
    except Exception as error:
        logger.exception("Unable to send account verification email")
        try:
            (
                get_client()
                .rpc(
                    "release_account_email_otp",
                    {
                        "p_user_id": str(user.id),
                        "p_code_hash": code_hash,
                    },
                )
                .execute()
            )
        except Exception:
            logger.exception("Unable to release failed email OTP issuance")
        raise HTTPException(503, "Verification email could not be sent") from error
    return {"status": "sent", "expires_in_seconds": 600}


@router.post("/auth/email-verification/verify")
def verify_email(
    request: EmailOtpRequest,
    user=Depends(authenticated_google_user),
) -> dict:
    if (user.app_metadata or {}).get("email_otp_verified"):
        return {"status": "verified"}
    verified = (
        get_client()
        .rpc(
            "verify_account_email_otp",
            {
                "p_user_id": str(user.id),
                "p_code_hash": _email_otp_hash(str(user.id), request.code),
            },
        )
        .execute()
    )
    if not verified.data:
        raise HTTPException(400, "The verification code is invalid or expired")

    _mark_verified(user)
    return {"status": "verified"}
