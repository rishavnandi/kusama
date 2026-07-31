from __future__ import annotations

import os
from functools import lru_cache

os.environ.setdefault("COMPOSIO_CACHE_DIR", "/tmp/kusama-composio")

from composio import Composio


SUPPORTED_TOOLKITS = {"gmail", "googledrive"}
DEFAULT_TOOLKIT_VERSIONS = {
    "gmail": "20260721_00",
    "googledrive": "20260721_00",
}


def toolkit_version(toolkit: str) -> str:
    if toolkit not in DEFAULT_TOOLKIT_VERSIONS:
        raise ValueError("Unsupported connector toolkit")
    return os.environ.get(
        f"COMPOSIO_{toolkit.upper()}_TOOLKIT_VERSION",
        DEFAULT_TOOLKIT_VERSIONS[toolkit],
    )


@lru_cache(maxsize=1)
def composio_client() -> Composio:
    api_key = os.environ.get("COMPOSIO_API_KEY")
    if not api_key:
        raise RuntimeError("Composio is not configured")
    return Composio(api_key=api_key)


def create_connect_link(user_id: str, toolkit: str, callback_url: str) -> dict:
    if toolkit not in SUPPORTED_TOOLKITS:
        raise ValueError("Unsupported connector toolkit")
    client = composio_client()
    auth_config_id = os.environ.get(f"COMPOSIO_{toolkit.upper()}_AUTH_CONFIG_ID")
    if toolkit == "googledrive" and not auth_config_id:
        raise RuntimeError("Google Drive requires COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID")
    if auth_config_id:
        request = client.connected_accounts.link(
            user_id=user_id,
            auth_config_id=auth_config_id,
            callback_url=callback_url,
            allow_multiple=True,
        )
    else:
        session = client.create(
            user_id=user_id,
            toolkits=[toolkit],
            multi_account={"enable": True},
        )
        request = session.authorize(toolkit, callback_url=callback_url)
    if not request.redirect_url:
        raise RuntimeError("Composio did not return a connect link")
    return {
        "connected_account_id": request.id,
        "redirect_url": request.redirect_url,
        "status": str(getattr(request.status, "value", request.status)).lower(),
    }


def read_connection_status(connected_account_id: str) -> str:
    account = composio_client().connected_accounts.get(connected_account_id)
    status = str(getattr(account.status, "value", account.status)).upper()
    if status == "ACTIVE":
        return "active"
    if status in {"EXPIRED", "FAILED", "ERROR"}:
        return "failed"
    if status in {"DISABLED", "DELETED"}:
        return "revoked"
    return "pending"
