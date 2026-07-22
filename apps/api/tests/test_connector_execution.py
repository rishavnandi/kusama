from types import SimpleNamespace

from kusama import connector_execution


def test_email_action_uses_pinned_user_scoped_connection(monkeypatch):
    calls = []

    class Query:
        def select(self, *_args):
            return self

        def eq(self, *_args):
            return self

        def single(self):
            return self

        def execute(self):
            return SimpleNamespace(
                data={"external_account_id": "ca-1", "status": "active"}
            )

    class Client:
        def table(self, name):
            assert name == "connections"
            return Query()

    class Tools:
        def execute(self, *args, **kwargs):
            calls.append((args, kwargs))
            return {"successful": True, "data": {}}

    monkeypatch.setattr(connector_execution, "get_client", Client)
    monkeypatch.setattr(
        connector_execution,
        "composio_client",
        lambda: SimpleNamespace(tools=Tools()),
    )

    result = connector_execution.execute_connector_action(
        {
            "actor_id": "user-1",
            "project_id": "project-1",
            "command_payload": {
                "connection_id": "connection-1",
                "action": "email_analysis",
                "recipient_email": "owner@example.com",
                "subject": "Analysis",
                "body": "Complete",
            },
        }
    )

    assert calls == [
        (
            ("GMAIL_SEND_EMAIL",),
            {
                "version": "20260721_00",
                "user_id": "user-1",
                "connected_account_id": "ca-1",
                "arguments": {
                    "recipient_email": "owner@example.com",
                    "subject": "Analysis",
                    "body": "Complete",
                    "is_html": False,
                },
            },
        )
    ]
    assert result["outputs"][0]["payload"]["content"] == "Analysis email sent."
