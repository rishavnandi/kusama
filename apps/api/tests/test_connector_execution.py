from types import SimpleNamespace

import pytest

from kusama import connector_execution


def test_best_model_email_uses_normalized_primary_score():
    body, message = connector_execution._best_model_email(
        {
            "experiments": [
                {
                    "id": "experiment-1",
                    "name": "Churn model",
                    "status": "succeeded",
                    "task": "binary_classification",
                    "target_column": "churned",
                    "primary_metric": "accuracy",
                }
            ],
            "candidates": [
                {
                    "experiment_id": "experiment-1",
                    "algorithm": "WeightedEnsemble",
                    "metrics": {
                        "primary_score": 0.91,
                        "predictor_model": "WeightedEnsemble_L2",
                    },
                }
            ],
        }
    )

    assert message == "Best model metrics email sent."
    assert "Model: Churn model" in body
    assert "accuracy: 0.91" in body
    assert "primary_score" not in body


def test_email_action_uses_pinned_user_scoped_connection(monkeypatch):
    calls = []
    filters = []

    class Query:
        def select(self, *_args):
            return self

        def eq(self, column, value):
            filters.append((column, value))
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
    assert filters == [
        ("id", "connection-1"),
        ("project_id", "project-1"),
        ("provider", "composio"),
        ("created_by", "user-1"),
    ]
    assert result["outputs"][0]["payload"]["content"] == "Analysis email sent."


def test_email_action_rejects_another_users_connection(monkeypatch):
    class Query:
        def select(self, *_args):
            return self

        def eq(self, column, value):
            if column == "created_by" and value != "owner-1":
                self.denied = True
            return self

        def single(self):
            return self

        def execute(self):
            return SimpleNamespace(data=None if getattr(self, "denied", False) else {})

    class Client:
        def table(self, name):
            assert name == "connections"
            return Query()

    monkeypatch.setattr(connector_execution, "get_client", Client)
    monkeypatch.setattr(
        connector_execution,
        "composio_client",
        lambda: pytest.fail("cross-user request reached Composio"),
    )

    with pytest.raises(ValueError, match="not active"):
        connector_execution.execute_connector_action(
            {
                "actor_id": "user-2",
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
