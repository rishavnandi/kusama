from types import SimpleNamespace
from enum import Enum

from kusama import connectors


def test_connect_link_is_scoped_to_stable_user(monkeypatch):
    calls = []
    session = SimpleNamespace(
        authorize=lambda toolkit, **options: (
            calls.append((toolkit, options))
            or SimpleNamespace(
                id="ca-123",
                redirect_url="https://connect.example/link",
                status="INITIATED",
            )
        )
    )
    client = SimpleNamespace(create=lambda **options: calls.append(options) or session)
    monkeypatch.delenv("COMPOSIO_GMAIL_AUTH_CONFIG_ID", raising=False)
    monkeypatch.setattr(connectors, "composio_client", lambda: client)

    result = connectors.create_connect_link(
        "user-123", "gmail", "https://app.example/settings"
    )

    assert calls[0] == {
        "user_id": "user-123",
        "toolkits": ["gmail"],
        "multi_account": {"enable": True},
    }
    assert calls[1] == (
        "gmail",
        {"callback_url": "https://app.example/settings"},
    )
    assert result["connected_account_id"] == "ca-123"


def test_auth_config_connect_allows_multiple_accounts(monkeypatch):
    calls = []

    client = SimpleNamespace(
        connected_accounts=SimpleNamespace(
            link=lambda **options: (
                calls.append(options)
                or SimpleNamespace(
                    id="ca-456",
                    redirect_url="https://connect.example/drive-link",
                    status="INITIATED",
                )
            )
        )
    )
    monkeypatch.setenv("COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID", "ac-drive")
    monkeypatch.setattr(connectors, "composio_client", lambda: client)

    result = connectors.create_connect_link(
        "user-123", "googledrive", "https://app.example/settings"
    )

    assert calls == [
        {
            "user_id": "user-123",
            "auth_config_id": "ac-drive",
            "callback_url": "https://app.example/settings",
            "allow_multiple": True,
        }
    ]
    assert result["connected_account_id"] == "ca-456"


def test_connection_status_is_reduced_to_public_states(monkeypatch):
    class Status(Enum):
        EXPIRED = "EXPIRED"

    client = SimpleNamespace(
        connected_accounts=SimpleNamespace(
            get=lambda _account_id: SimpleNamespace(status=Status.EXPIRED)
        )
    )
    monkeypatch.setattr(connectors, "composio_client", lambda: client)

    assert connectors.read_connection_status("ca-123") == "failed"


def test_drive_connect_requires_auth_config(monkeypatch):
    monkeypatch.delenv("COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID", raising=False)
    monkeypatch.setattr(connectors, "composio_client", lambda: SimpleNamespace())

    try:
        connectors.create_connect_link(
            "user-123", "googledrive", "https://app.example/settings"
        )
    except RuntimeError as error:
        assert "COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID" in str(error)
    else:
        raise AssertionError("Expected Google Drive auth configuration error")
