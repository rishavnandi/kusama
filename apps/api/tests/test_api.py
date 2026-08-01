import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import modal
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from kusama import api, email_verification, operations
from kusama.auth import authenticated_google_user, authenticated_user_id
from kusama.store import (
    DatasetNotFoundError,
    ExecutionLimitError,
    WorkspaceDeletionError,
    WorkspaceNotFoundError,
    WorkspacePermissionError,
)

USER_ID = "10000000-0000-0000-0000-000000000001"
PROJECT_ID = "30000000-0000-0000-0000-000000000001"
WORKSPACE_ID = "20000000-0000-0000-0000-000000000001"
VERSION_ID = "50000000-0000-0000-0000-000000000001"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        api,
        "reserve_expensive_api_operation",
        lambda *_args: nullcontext(),
    )
    monkeypatch.setattr(
        api,
        "get_dataset_workspace_id",
        lambda *_args: WORKSPACE_ID,
    )
    monkeypatch.setattr(
        api,
        "get_remote_import_workspace_id",
        lambda *_args: WORKSPACE_ID,
    )
    api.app.dependency_overrides[authenticated_user_id] = lambda: USER_ID
    api.app.dependency_overrides[authenticated_google_user] = lambda: SimpleNamespace(
        id=USER_ID,
        email="owner@example.com",
        email_confirmed_at="2026-07-26T00:00:00Z",
        app_metadata={"provider": "google"},
    )
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_observability_configures_posthog_for_serverless(monkeypatch):
    monkeypatch.setenv("POSTHOG_API_KEY", "phc_test")
    monkeypatch.setenv("POSTHOG_HOST", "https://eu.i.posthog.com")
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    monkeypatch.setattr(operations.posthog, "api_key", None)
    monkeypatch.setattr(operations.posthog, "host", None)
    monkeypatch.setattr(operations.posthog, "sync_mode", False)
    monkeypatch.setattr(operations.resend, "api_key", "")
    monkeypatch.setattr(operations.stripe, "api_key", "")

    operations.initialize_observability()

    assert operations.posthog.api_key == "phc_test"
    assert operations.posthog.host == "https://eu.i.posthog.com"
    assert operations.posthog.sync_mode is True


def test_inference_base_url_uses_public_api_configuration(monkeypatch):
    monkeypatch.setenv("KUSAMA_PUBLIC_API_URL", "https://api.example.com/")
    operations._inference_base_url.cache_clear()

    assert operations._inference_base_url() == "https://api.example.com"

    operations._inference_base_url.cache_clear()


def test_legacy_multipart_upload_is_not_available(client):
    response = client.post("/datasets")

    assert response.status_code == 404


def test_product_studio_uses_authorized_project_contract(monkeypatch, client):
    monkeypatch.setattr(
        api,
        "get_product_studio",
        lambda user_id, project_id: {
            "user_id": user_id,
            "project_id": project_id,
            "runs": [],
        },
    )

    response = client.get(f"/projects/{PROJECT_ID}/studio")

    assert response.status_code == 200
    assert response.json() == {
        "user_id": USER_ID,
        "project_id": PROJECT_ID,
        "runs": [],
    }


def test_delete_deployment_reports_the_blocking_dependency(monkeypatch, client):
    class Query:
        def __init__(self, data=None, *, deleting=False):
            self.data = data
            self.deleting = deleting

        def select(self, *_args):
            return self

        def eq(self, *_args):
            return self

        def maybe_single(self):
            return self

        def delete(self):
            self.deleting = True
            return self

        def execute(self):
            if self.deleting:
                raise APIError(
                    {
                        "code": "23503",
                        "message": (
                            'update or delete on table "deployments" violates '
                            'foreign key constraint '
                            '"prediction_events_deployment_id_fkey" on table '
                            '"prediction_events"'
                        ),
                    }
                )
            return SimpleNamespace(
                data={"id": "deployment-1", "project_id": PROJECT_ID}
            )

    class Client:
        def table(self, _name):
            return Query()

    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(project_id=PROJECT_ID, role="owner"),
    )
    monkeypatch.setattr(operations, "get_client", Client)

    response = client.delete(
        f"/projects/{PROJECT_ID}/resources/deployments/deployment-1"
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Delete dependent resources first: prediction events."
    }


def test_prediction_config_exposes_key_metadata_without_secrets(monkeypatch):
    deployment = {
        "id": "deployment-1",
        "project_id": PROJECT_ID,
        "name": "production",
        "status": "active",
        "active_model_version_id": "model-1",
    }
    model = {
        "id": "model-1",
        "name": "model",
        "version": 1,
        "task": "binary_classification",
        "input_schema": {"properties": {}},
        "output_schema": {},
    }
    keys = [
        {
            "id": "key-1",
            "name": "production client",
            "key_prefix": "ksm_live_abc",
            "rate_limit_per_minute": 60,
            "expires_at": None,
            "revoked_at": None,
            "created_at": "2026-08-01T00:00:00+00:00",
        }
    ]

    class Query:
        def __init__(self, table):
            self.table_name = table

        def select(self, *_args):
            return self

        def eq(self, *_args):
            return self

        def single(self):
            return self

        def maybe_single(self):
            return self

        def order(self, *_args, **_kwargs):
            return self

        def execute(self):
            data = {
                "deployments": deployment,
                "model_versions": model,
                "prediction_api_keys": keys,
            }[self.table_name]
            return SimpleNamespace(data=data)

    class Client:
        def table(self, table):
            return Query(table)

    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(project_id=PROJECT_ID, role="owner"),
    )
    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(
        operations,
        "_inference_base_url",
        lambda: "https://inference.example.com",
    )

    result = operations.prediction_config("deployment-1", USER_ID)

    assert result["api_keys"] == keys
    assert "key_hash" not in result["api_keys"][0]


def test_run_cancel_updates_ledger_and_propagates_event(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        api,
        "control_run",
        lambda user_id, run_id, action, reason: (
            calls.append((user_id, run_id, action, reason))
            or {"id": run_id, "status": "cancelled"}
        ),
    )

    async def cancel(run_id, user_id):
        calls.append(("event", run_id, user_id))

    monkeypatch.setattr(api, "enqueue_run_cancellation", cancel)
    response = client.post(
        "/runs/60000000-0000-0000-0000-000000000001/cancel",
        json={"reason": "No longer needed"},
    )

    assert response.status_code == 202
    assert response.json()["status"] == "cancelled"
    assert calls[-1] == (
        "event",
        "60000000-0000-0000-0000-000000000001",
        USER_ID,
    )


def test_run_retry_dispatches_a_new_attempt(monkeypatch, client):
    calls = []
    retried = {
        "id": "60000000-0000-0000-0000-000000000002",
        "project_id": PROJECT_ID,
        "status": "queued",
    }
    monkeypatch.setattr(api, "control_run", lambda *_args: retried)

    async def enqueue(run_id, user_id, project_id):
        calls.append((run_id, user_id, project_id))

    monkeypatch.setattr(api, "enqueue_run", enqueue)
    monkeypatch.setattr(api, "mark_run_dispatched", lambda run_id: calls.append(run_id))
    response = client.post(
        "/runs/60000000-0000-0000-0000-000000000001/retry",
        json={"reason": "Transient provider failure"},
    )

    assert response.status_code == 202
    assert calls[0] == (retried["id"], USER_ID, PROJECT_ID)
    assert calls[1] == retried["id"]


@pytest.mark.parametrize(
    ("payload", "status_code"),
    [
        (
            {
                "filename": "customers.json",
                "size_bytes": 2,
                "idempotency_key": "upload-key-123456789",
            },
            400,
        ),
        (
            {
                "filename": "customers.csv",
                "size_bytes": 0,
                "idempotency_key": "upload-key-123456789",
            },
            422,
        ),
        (
            {
                "filename": "customers.csv",
                "size_bytes": api.MAX_UPLOAD_BYTES + 1,
                "idempotency_key": "upload-key-123456789",
            },
            422,
        ),
    ],
)
def test_upload_intent_rejects_invalid_files(client, payload, status_code):
    response = client.post("/datasets/upload-intents", json=payload)

    assert response.status_code == status_code


def test_direct_upload_intent_and_completion(monkeypatch, client):
    captured = {}
    monkeypatch.setattr(
        api,
        "create_dataset_upload_intent",
        lambda name, filename, size, user_id, key, dataset_id: (
            captured.update(
                name=name,
                filename=filename,
                size=size,
                user_id=user_id,
                key=key,
                dataset_id=dataset_id,
            )
            or SimpleNamespace(
                version_id="1f4cd7c5-34b8-4b27-98b5-71133ec69f1f",
                upload_path="workspace/dataset/version/original.csv",
                source_format="csv",
                status="processing",
            )
        ),
    )

    def finalize(version_id, user_id):
        captured.update(finalized_version_id=version_id, finalized_user_id=user_id)
        return True

    monkeypatch.setattr(api, "finalize_dataset_upload", finalize)

    async def enqueue(version_id, user_id):
        captured.update(enqueued_version_id=version_id, enqueued_user_id=user_id)

    monkeypatch.setattr(api, "enqueue_dataset", enqueue)
    monkeypatch.setattr(
        api,
        "mark_dataset_dispatched",
        lambda version_id: captured.update(dispatched_version_id=version_id),
    )

    intent = client.post(
        "/datasets/upload-intents",
        json={
            "filename": "customers.csv",
            "name": "Customer churn",
            "size_bytes": 24,
            "idempotency_key": "upload-key-123456789",
        },
    )
    complete = client.post("/datasets/1f4cd7c5-34b8-4b27-98b5-71133ec69f1f/complete")

    assert intent.status_code == 201
    assert intent.json()["upload_path"].endswith("original.csv")
    assert complete.status_code == 202
    assert captured["key"] == "upload-key-123456789"
    assert captured["dataset_id"] is None
    assert captured["user_id"] == USER_ID
    assert captured["finalized_user_id"] == USER_ID
    assert captured["enqueued_version_id"] == intent.json()["version_id"]
    assert captured["enqueued_user_id"] == USER_ID
    assert captured["dispatched_version_id"] == intent.json()["version_id"]


def test_failed_dispatch_remains_recoverable(monkeypatch, client):
    monkeypatch.setattr(api, "finalize_dataset_upload", lambda *_args: True)
    monkeypatch.setattr(
        api,
        "mark_dataset_failed",
        lambda *_args: pytest.fail("dispatch failure marked the dataset failed"),
    )

    async def unavailable(*_args):
        raise RuntimeError("Inngest unavailable")

    monkeypatch.setattr(api, "enqueue_dataset", unavailable)

    response = client.post("/datasets/1f4cd7c5-34b8-4b27-98b5-71133ec69f1f/complete")

    assert response.status_code == 503
    assert response.json() == {"detail": api.DATASET_INGESTION_ERROR}


def test_complete_upload_does_not_mark_unauthorized_version_failed(monkeypatch, client):
    monkeypatch.setattr(
        api,
        "finalize_dataset_upload",
        lambda *_args: (_ for _ in ()).throw(
            DatasetNotFoundError("Dataset version not found")
        ),
    )
    monkeypatch.setattr(
        api,
        "mark_dataset_failed",
        lambda *_args: pytest.fail("unauthorized completion marked a dataset failed"),
    )

    response = client.post("/datasets/20000000-0000-0000-0000-000000000001/complete")

    assert response.status_code == 404


def test_cancel_upload_cancels_dispatched_ingestion(monkeypatch, client):
    calls = []
    monkeypatch.setattr(api, "cancel_dataset_upload", lambda *_args: False)

    async def enqueue_cancel(version_id, user_id):
        calls.append(("enqueue", version_id, user_id))

    monkeypatch.setattr(api, "enqueue_dataset_cancellation", enqueue_cancel)
    monkeypatch.setattr(
        api,
        "mark_dataset_ingestion_cancelled",
        lambda version_id, user_id: calls.append(("mark", version_id, user_id)),
    )

    response = client.delete("/datasets/20000000-0000-0000-0000-000000000001/upload")

    assert response.status_code == 204
    assert calls == [
        ("mark", "20000000-0000-0000-0000-000000000001", USER_ID),
        (
            "enqueue",
            "20000000-0000-0000-0000-000000000001",
            USER_ID,
        ),
    ]


def test_upload_requires_workspace_write_access(monkeypatch, client):
    def denied(*_args):
        raise WorkspacePermissionError("denied")

    monkeypatch.setattr(api, "create_dataset_upload_intent", denied)
    response = client.post(
        "/datasets/upload-intents",
        json={
            "filename": "customers.csv",
            "size_bytes": 4,
            "idempotency_key": "upload-key-123456789",
        },
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Workspace write access is required"}


def test_dataset_routes_require_authentication():
    client = TestClient(api.app)
    response = client.post(
        "/datasets/upload-intents",
        json={
            "filename": "customers.csv",
            "size_bytes": 4,
            "idempotency_key": "upload-key-123456789",
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_reads_project_context(monkeypatch, client):
    catalog = {
        "active": {"project_id": "project-id"},
        "workspaces": [],
        "datasets": [],
        "analyses": [],
        "activity": [],
    }
    monkeypatch.setattr(api, "get_project_catalog", lambda user_id: catalog)

    response = client.get("/project-context")

    assert response.status_code == 200
    assert response.json() == catalog


def test_submit_run_uses_shared_command_interface_and_dispatches_once(
    monkeypatch, client
):
    calls = []
    monkeypatch.setattr(
        api,
        "submit_command",
        lambda submission, user_id: (
            calls.append(("submit", submission.command.kind, user_id))
            or {"id": "run-id", "status": "queued", "created": True}
        ),
    )

    async def enqueue(run_id, user_id, project_id):
        calls.append(("enqueue", run_id, user_id, project_id))

    monkeypatch.setattr(api, "enqueue_run", enqueue)
    monkeypatch.setattr(
        api,
        "mark_run_dispatched",
        lambda run_id: calls.append(("dispatched", run_id)),
    )

    response = client.post(
        "/runs",
        json={
            "project_id": PROJECT_ID,
            "idempotency_key": "analysis-key-123456",
            "command": {
                "kind": "analysis.sql",
                "dataset_version_id": VERSION_ID,
                "name": "Churn summary",
                "sql": "SELECT count(*) FROM dataset",
            },
        },
    )

    assert response.status_code == 202
    assert response.json()["id"] == "run-id"
    assert calls == [
        ("submit", "analysis.sql", USER_ID),
        ("enqueue", "run-id", USER_ID, PROJECT_ID),
        ("dispatched", "run-id"),
    ]


def test_reads_version_history_comparison_lineage_and_distributions(
    monkeypatch, client
):
    monkeypatch.setattr(api, "list_dataset_versions", lambda *_args: [{"id": "v1"}])
    monkeypatch.setattr(
        api,
        "compare_dataset_versions",
        lambda *_args: {"base_version": 1, "target_version": 2},
    )
    monkeypatch.setattr(
        api, "get_dataset_lineage", lambda *_args: [{"relationship": "imported"}]
    )
    monkeypatch.setattr(
        api,
        "get_dataset_distributions",
        lambda *_args: {"status": "complete", "columns": []},
    )

    assert client.get("/datasets/version-id/versions").json() == [{"id": "v1"}]
    assert client.get("/datasets/version-id/compare/other-id").json() == {
        "base_version": 1,
        "target_version": 2,
    }
    assert client.get("/datasets/version-id/lineage").json() == [
        {"relationship": "imported"}
    ]
    assert client.get("/datasets/version-id/distributions").json() == {
        "status": "complete",
        "columns": [],
    }


def test_creates_and_activates_projects(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        api,
        "create_workspace",
        lambda user_id, workspace_name, project_name: (
            calls.append(("workspace", user_id, workspace_name, project_name))
            or "project-1"
        ),
    )
    monkeypatch.setattr(
        api,
        "create_project",
        lambda user_id, workspace_id, name: (
            calls.append(("project", user_id, workspace_id, name)) or "project-2"
        ),
    )
    monkeypatch.setattr(
        api,
        "activate_project",
        lambda user_id, project_id: calls.append(("activate", user_id, project_id)),
    )

    workspace = client.post(
        "/workspaces",
        json={"workspace_name": "Research", "project_name": "Forecasting"},
    )
    project = client.post(
        "/projects", json={"workspace_id": "workspace-1", "name": "Retention"}
    )
    activated = client.post("/projects/project-2/activate")

    assert workspace.json() == {"project_id": "project-1"}
    assert project.json() == {"project_id": "project-2"}
    assert activated.status_code == 204
    assert calls == [
        ("workspace", USER_ID, "Research", "Forecasting"),
        ("project", USER_ID, "workspace-1", "Retention"),
        ("activate", USER_ID, "project-2"),
    ]


def test_renames_and_archives_projects(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        api,
        "rename_project",
        lambda user_id, project_id, name: calls.append(
            ("rename", user_id, project_id, name)
        ),
    )
    monkeypatch.setattr(
        api,
        "archive_project",
        lambda user_id, project_id: calls.append(("archive", user_id, project_id)),
    )

    renamed = client.patch("/projects/project-1", json={"name": "Renamed"})
    archived = client.post("/projects/project-1/archive")

    assert renamed.status_code == 204
    assert archived.status_code == 204
    assert calls == [
        ("rename", USER_ID, "project-1", "Renamed"),
        ("archive", USER_ID, "project-1"),
    ]


def test_project_mutations_preserve_not_found_and_permission_distinctions(
    monkeypatch, client
):
    def missing(*_args):
        raise api.ProjectNotFoundError("missing")

    def denied(*_args):
        raise WorkspacePermissionError("denied")

    monkeypatch.setattr(api, "activate_project", missing)
    monkeypatch.setattr(api, "rename_project", denied)

    not_found = client.post("/projects/missing/activate")
    forbidden = client.patch("/projects/project-1", json={"name": "Nope"})

    assert not_found.status_code == 404
    assert forbidden.status_code == 403


def test_create_project_preserves_workspace_not_found_message(monkeypatch, client):
    monkeypatch.setattr(
        api,
        "create_project",
        lambda *_args: (_ for _ in ()).throw(
            WorkspaceNotFoundError("Workspace not found")
        ),
    )

    response = client.post(
        "/projects", json={"workspace_id": "missing", "name": "Project"}
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Workspace not found"}


def test_delete_workspace_requires_owner_and_returns_no_content(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        api,
        "delete_workspace",
        lambda workspace_id, user_id: calls.append((workspace_id, user_id)),
    )

    response = client.delete("/workspaces/workspace-1")

    assert response.status_code == 204
    assert calls == [("workspace-1", USER_ID)]


def test_delete_workspace_reports_storage_cleanup_failure(monkeypatch, client):
    monkeypatch.setattr(
        api,
        "delete_workspace",
        lambda *_args: (_ for _ in ()).throw(
            WorkspaceDeletionError("Workspace files could not be deleted")
        ),
    )

    response = client.delete("/workspaces/workspace-1")

    assert response.status_code == 503
    assert response.json() == {"detail": "Workspace files could not be deleted"}


def test_create_project_returns_conflict_when_plan_limit_is_reached(
    monkeypatch, client
):
    monkeypatch.setattr(
        api,
        "create_project",
        lambda *_args: (_ for _ in ()).throw(
            api.PlanLimitError("Project plan limit reached")
        ),
    )

    response = client.post(
        "/projects", json={"workspace_id": "workspace-1", "name": "Project"}
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Project plan limit reached"}


def test_billing_checkout_links_subscription_to_account(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(workspace_id="workspace-1", role="owner"),
    )
    monkeypatch.setenv("STRIPE_PRICE_ID", "price-pro")
    monkeypatch.setenv("STRIPE_COMPUTE_PRICE_ID", "price-compute")
    monkeypatch.setattr(operations.stripe, "api_key", "sk_test")
    monkeypatch.setattr(
        operations,
        "_account_entitlement",
        lambda _user_id: {
            "plan": "free",
            "stripe_customer_id": "cus-existing",
        },
    )
    monkeypatch.setattr(
        operations.stripe.checkout.Session,
        "create",
        lambda **values: (
            calls.append(values) or SimpleNamespace(url="https://checkout")
        ),
    )

    response = client.post("/billing/checkout")

    assert response.json() == {"url": "https://checkout"}
    assert calls[0]["client_reference_id"] == USER_ID
    assert calls[0]["customer"] == "cus-existing"
    assert calls[0]["line_items"] == [
        {"price": "price-pro", "quantity": 1},
        {"price": "price-compute"},
    ]
    assert calls[0]["subscription_data"]["metadata"] == {
        "user_id": USER_ID,
        "workspace_id": "workspace-1",
    }
    assert calls[0]["idempotency_key"].startswith(f"checkout-{USER_ID}-")


def test_workspace_operations_allows_missing_budget(monkeypatch):
    class Query:
        def __init__(self, result):
            self.result = result

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: self

        def execute(self):
            return self.result

    class Client:
        def table(self, name):
            if name == "workspace_budgets":
                return Query(None)
            return Query(SimpleNamespace(data=[]))

    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(
            workspace_id="workspace-1",
            project_id="project-1",
            role="owner",
        ),
    )
    monkeypatch.setattr(operations, "get_client", Client)

    result = operations.read_workspace_operations("workspace-1", USER_ID)

    assert result["budget"] is None


def test_billing_webhook_downgrades_cancelled_subscription(monkeypatch, client):
    writes = []

    class Query:
        def execute(self):
            return SimpleNamespace(data=[])

    class Client:
        def rpc(self, name, values):
            writes.append((name, values))
            return Query()

    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(
        operations.stripe.Webhook,
        "construct_event",
        lambda *_args: {
            "id": "evt-1",
            "created": 1_750_000_000,
            "type": "customer.subscription.deleted",
            "livemode": False,
            "data": {
                "object": {
                    "id": "sub-1",
                    "customer": "cus-1",
                    "status": "canceled",
                    "metadata": {
                        "user_id": USER_ID,
                        "workspace_id": "workspace-1",
                    },
                }
            },
        },
    )

    response = client.post(
        "/billing/webhooks/stripe",
        content=b"{}",
        headers={"stripe-signature": "signature"},
    )

    assert response.json() == {"received": True}
    assert writes[0][0] == "apply_billing_event"
    assert writes[0][1] == {
        "p_event_id": "evt-1",
        "p_event_type": "customer.subscription.deleted",
        "p_event_created": 1_750_000_000,
        "p_livemode": False,
        "p_user_id": USER_ID,
        "p_workspace_id": "workspace-1",
        "p_plan": "free",
        "p_subscription_status": "canceled",
        "p_customer_id": "cus-1",
        "p_subscription_id": "sub-1",
        "p_price_id": None,
        "p_current_period_end": None,
        "p_cancel_at_period_end": False,
    }


def test_billing_checkout_rejects_admin_accounts(monkeypatch, client):
    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(workspace_id="workspace-1", role="owner"),
    )
    monkeypatch.setattr(
        operations,
        "_account_entitlement",
        lambda _user_id: {"plan": "admin"},
    )

    response = client.post("/billing/checkout")

    assert response.status_code == 409
    assert response.json() == {"detail": "Admin accounts already have unlimited access"}


def test_billing_portal_reuses_customer(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        operations,
        "get_active_project",
        lambda _user_id: SimpleNamespace(workspace_id="workspace-1", role="owner"),
    )
    monkeypatch.setattr(
        operations,
        "_account_entitlement",
        lambda _user_id: {"plan": "pro", "stripe_customer_id": "cus-1"},
    )
    monkeypatch.setattr(operations.stripe, "api_key", "sk_test")
    monkeypatch.setattr(
        operations.stripe.billing_portal.Session,
        "create",
        lambda **values: calls.append(values) or SimpleNamespace(url="https://portal"),
    )

    response = client.post("/billing/portal")

    assert response.json() == {"url": "https://portal"}
    assert calls[0]["customer"] == "cus-1"


def test_billing_status_does_not_expose_stripe_identifiers(monkeypatch, client):
    monkeypatch.setattr(
        operations,
        "_account_entitlement",
        lambda _user_id: {
            "plan": "pro",
            "subscription_status": "active",
            "stripe_customer_id": "cus-secret",
            "stripe_subscription_id": "sub-secret",
            "stripe_price_id": "price-secret",
        },
    )

    response = client.get("/billing/status")

    assert response.status_code == 200
    assert response.json()["plan"] == "pro"
    assert (
        not {
            "stripe_customer_id",
            "stripe_subscription_id",
            "stripe_price_id",
        }
        & response.json().keys()
    )


def test_account_email_otp_is_hashed_and_sent_with_idempotency(
    monkeypatch, client
):
    rpc_calls = []
    emails = []

    class Query:
        def execute(self):
            return SimpleNamespace(data="issued")

    class Client:
        def rpc(self, name, values):
            rpc_calls.append((name, values))
            return Query()

    monkeypatch.setattr(email_verification, "get_client", Client)
    monkeypatch.setattr(email_verification.resend, "api_key", "re_test")
    monkeypatch.setenv("KUSAMA_OTP_SECRET", "x" * 32)
    monkeypatch.setattr(
        email_verification.secrets,
        "randbelow",
        lambda _limit: 123456,
    )
    monkeypatch.setattr(
        email_verification.resend.Emails,
        "send",
        lambda **values: emails.append(values) or SimpleNamespace(id="email-1"),
    )

    response = client.post("/auth/email-verification/send")

    assert response.status_code == 200
    assert response.json()["status"] == "sent"
    assert rpc_calls[0][0] == "issue_account_email_otp"
    assert rpc_calls[0][1]["p_code_hash"] != "123456"
    assert len(rpc_calls[0][1]["p_code_hash"]) == 64
    assert "123456" in emails[0]["params"]["html"]
    assert emails[0]["options"]["idempotency_key"].startswith(
        f"email-verification/{USER_ID}/"
    )


def test_failed_account_otp_email_releases_the_cooldown(monkeypatch, client):
    rpc_calls = []

    class Query:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class Client:
        def rpc(self, name, values):
            rpc_calls.append((name, values))
            return Query("issued" if name == "issue_account_email_otp" else True)

    monkeypatch.setattr(email_verification, "get_client", Client)
    monkeypatch.setattr(email_verification.resend, "api_key", "re_test")
    monkeypatch.setenv("KUSAMA_OTP_SECRET", "x" * 32)

    def reject_email(**_values):
        raise RuntimeError("rejected")

    monkeypatch.setattr(
        email_verification.resend.Emails,
        "send",
        reject_email,
    )

    response = client.post("/auth/email-verification/send")

    assert response.status_code == 503
    assert [name for name, _values in rpc_calls] == [
        "issue_account_email_otp",
        "release_account_email_otp",
    ]
    assert (
        rpc_calls[0][1]["p_code_hash"]
        == rpc_calls[1][1]["p_code_hash"]
    )


def test_account_email_otp_verification_updates_app_metadata(
    monkeypatch, client
):
    updates = []

    class Query:
        def execute(self):
            return SimpleNamespace(data=True)

    class Admin:
        def update_user_by_id(self, user_id, attributes):
            updates.append((user_id, attributes))

    class Client:
        auth = SimpleNamespace(admin=Admin())

        def rpc(self, _name, _values):
            return Query()

    monkeypatch.setattr(email_verification, "get_client", Client)
    monkeypatch.setenv("KUSAMA_OTP_SECRET", "x" * 32)

    response = client.post(
        "/auth/email-verification/verify",
        json={"code": "123456"},
    )

    assert response.json() == {"status": "verified"}
    assert updates == [
        (
            USER_ID,
            {
                "app_metadata": {
                    "provider": "google",
                    "email_otp_verified": True,
                }
            },
        )
    ]


def test_run_notifications_use_resend_idempotency_and_completion_copy(
    monkeypatch,
):
    emails = []
    updates = []
    failures = []
    outbox = [
        {
            "id": "notification-malformed",
            "user_id": USER_ID,
            "template": "run_failed",
            "payload": {},
            "delivery_attempts": 0,
        },
        {
            "id": "notification-poison",
            "user_id": USER_ID,
            "template": "run_failed",
            "payload": {"command_type": "model.register"},
            "delivery_attempts": 0,
        },
        {
            "id": "notification-1",
            "user_id": USER_ID,
            "template": "run_succeeded",
            "payload": {"command_type": "analysis.python"},
            "delivery_attempts": 0,
        },
        {
            "id": "notification-2",
            "user_id": USER_ID,
            "template": "run_succeeded",
            "payload": {"command_type": "training.start"},
            "delivery_attempts": 0,
        },
        {
            "id": "notification-3",
            "user_id": USER_ID,
            "template": "run_cancelled",
            "payload": {"command_type": "analysis.sql"},
            "delivery_attempts": 0,
        },
    ]

    class Table:
        def __init__(self):
            self.values = None

        def select(self, *_args):
            return self

        def is_(self, *_args):
            return self

        def order(self, *_args):
            return self

        def limit(self, *_args):
            return self

        def update(self, values):
            self.values = values
            return self

        def eq(self, *_args):
            return self

        def execute(self):
            if self.values:
                updates.append(self.values)
                return SimpleNamespace(data=True)
            return SimpleNamespace(data=outbox)

    class Admin:
        def get_user_by_id(self, _user_id):
            return SimpleNamespace(
                user=SimpleNamespace(email="owner@example.com")
            )

    class Client:
        auth = SimpleNamespace(admin=Admin())

        def table(self, _name):
            return Table()

        def rpc(self, name, values):
            failures.append((name, values))
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=1))

    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(operations.resend, "api_key", "re_test")

    def send_email(**values):
        if values["params"]["subject"] == "Kusama run failed":
            raise RuntimeError("permanent recipient rejection")
        emails.append(values)
        return SimpleNamespace(id="email-1")

    monkeypatch.setattr(
        operations.resend.Emails,
        "send",
        send_email,
    )

    assert operations.deliver_pending_notifications() == 3
    assert [email["params"]["subject"] for email in emails] == [
        "Kusama analysis complete",
        "Kusama model build complete",
        "Kusama analysis cancelled",
    ]
    assert [email["options"]["idempotency_key"] for email in emails] == [
        "run-notification/notification-1",
        "run-notification/notification-2",
        "run-notification/notification-3",
    ]
    assert failures == [
        (
            "record_notification_delivery_failure",
            {
                "p_notification_id": "notification-poison",
                "p_error": "Transactional email delivery failed.",
            },
        )
    ]
    assert len(updates) == 4
    assert updates[0]["last_error"] == "Notification content is invalid."


def test_compute_usage_outbox_reports_idempotent_meter_event(monkeypatch):
    meter_events = []
    calls = []

    class Query:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            if name == "claim_billing_usage_events":
                return Query(
                    [
                        {
                            "run_id": "run-1",
                            "stripe_customer_id": "cus-1",
                            "amount_microusd": 1250,
                        }
                    ]
                )
            return Query(True)

    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(operations.stripe, "api_key", "sk_test")
    monkeypatch.setenv("STRIPE_COMPUTE_METER_EVENT_NAME", "kusama_compute_microusd")
    monkeypatch.setattr(
        operations.stripe.billing.MeterEvent,
        "create",
        lambda **values: meter_events.append(values) or SimpleNamespace(id="me-1"),
    )

    assert operations.deliver_pending_compute_usage() == 1
    assert meter_events == [
        {
            "event_name": "kusama_compute_microusd",
            "identifier": "run-1",
            "payload": {"stripe_customer_id": "cus-1", "value": "1250"},
            "idempotency_key": "compute-run-run-1",
        }
    ]
    assert [call[0] for call in calls] == [
        "claim_billing_usage_events",
        "complete_billing_usage_event",
    ]
    assert calls[1][1]["p_worker_id"] == calls[0][1]["p_worker_id"]


def test_billing_webhook_only_grants_pro_for_configured_catalog(monkeypatch, client):
    writes = []

    class Query:
        def execute(self):
            return SimpleNamespace(data=True)

    class Client:
        def rpc(self, name, values):
            writes.append((name, values))
            return Query()

    subscription = {
        "id": "sub-1",
        "customer": "cus-1",
        "status": "active",
        "metadata": {"user_id": USER_ID, "workspace_id": "workspace-1"},
        "items": {
            "data": [
                {"price": {"id": "price-pro"}},
                {"price": {"id": "price-compute"}},
            ]
        },
    }
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_PRICE_ID", "price-pro")
    monkeypatch.setenv("STRIPE_COMPUTE_PRICE_ID", "price-compute")
    monkeypatch.setattr(operations.stripe, "api_key", "sk_test")
    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(
        operations.stripe.Subscription,
        "retrieve",
        lambda *_args, **_kwargs: operations.stripe.Subscription.construct_from(
            subscription, "sk_test"
        ),
    )
    monkeypatch.setattr(
        operations.stripe.Webhook,
        "construct_event",
        lambda *_args: operations.stripe.Event.construct_from(
            {
                "id": "evt-paid",
                "created": 1_750_000_000,
                "type": "customer.subscription.updated",
                "livemode": False,
                "data": {"object": subscription},
            },
            "sk_test",
        ),
    )

    response = client.post(
        "/billing/webhooks/stripe",
        content=b"{}",
        headers={"stripe-signature": "signature"},
    )

    assert response.status_code == 200
    assert writes[0][1]["p_plan"] == "pro"
    assert writes[0][1]["p_price_id"] == "price-pro"


def test_billing_webhook_rejects_unconfigured_subscription_catalog(monkeypatch, client):
    writes = []

    class Query:
        def execute(self):
            return SimpleNamespace(data=True)

    class Client:
        def rpc(self, name, values):
            writes.append((name, values))
            return Query()

    subscription = {
        "id": "sub-other",
        "customer": "cus-other",
        "status": "active",
        "metadata": {"user_id": USER_ID, "workspace_id": "workspace-1"},
        "items": {"data": [{"price": {"id": "price-attacker"}}]},
    }
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_PRICE_ID", "price-pro")
    monkeypatch.setenv("STRIPE_COMPUTE_PRICE_ID", "price-compute")
    monkeypatch.setattr(operations.stripe, "api_key", "sk_test")
    monkeypatch.setattr(operations, "get_client", Client)
    monkeypatch.setattr(
        operations.stripe.Subscription,
        "retrieve",
        lambda *_args, **_kwargs: subscription,
    )
    monkeypatch.setattr(
        operations.stripe.Webhook,
        "construct_event",
        lambda *_args: {
            "id": "evt-other",
            "created": 1_750_000_000,
            "type": "customer.subscription.updated",
            "livemode": False,
            "data": {"object": subscription},
        },
    )

    response = client.post(
        "/billing/webhooks/stripe",
        content=b"{}",
        headers={"stripe-signature": "signature"},
    )

    assert response.status_code == 200
    assert writes[0][1]["p_plan"] == "free"
    assert writes[0][1]["p_price_id"] is None


def test_read_dataset_only_maps_missing_versions_to_not_found(monkeypatch, client):
    def missing(_version_id, _user_id):
        raise DatasetNotFoundError("missing")

    monkeypatch.setattr(api, "get_dataset", missing)
    response = client.get("/datasets/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404


def test_read_dataset_surfaces_backend_failures(monkeypatch, client):
    def unavailable(_version_id, _user_id):
        raise RuntimeError("Supabase unavailable")

    monkeypatch.setattr(api, "get_dataset", unavailable)
    response = TestClient(api.app, raise_server_exceptions=False).get(
        "/datasets/00000000-0000-0000-0000-000000000000"
    )

    assert response.status_code == 500


def test_run_query_only_maps_missing_versions_to_not_found(monkeypatch, client):
    def missing(_version_id, _user_id):
        raise DatasetNotFoundError("missing")

    monkeypatch.setattr(api, "download_normalized", missing)
    response = client.post(
        "/datasets/00000000-0000-0000-0000-000000000000/query",
        json={"sql": "SELECT 1"},
    )

    assert response.status_code == 404


def test_run_query_maps_database_quota_to_too_many_requests(monkeypatch, client):
    def limited(*_args):
        raise ExecutionLimitError("Dataset query quota exceeded")

    monkeypatch.setattr(api, "reserve_expensive_api_operation", limited)

    response = client.post(
        "/datasets/00000000-0000-0000-0000-000000000000/query",
        json={"sql": "SELECT 1"},
    )

    assert response.status_code == 429
    assert response.json() == {"detail": "Dataset query quota exceeded"}


def test_remote_import_reserves_quota_before_network_access(monkeypatch, client):
    def limited(*_args):
        raise ExecutionLimitError("Remote import quota exceeded")

    monkeypatch.setattr(api, "reserve_expensive_api_operation", limited)
    monkeypatch.setattr(
        api,
        "upload_remote_dataset",
        lambda *_args: pytest.fail("network access started before quota reservation"),
    )

    response = client.post(
        "/datasets/remote-imports",
        json={
            "url": "https://example.com/dataset.csv",
            "idempotency_key": "remote-import-test-key",
        },
    )

    assert response.status_code == 429
    assert response.json() == {"detail": "Remote import quota exceeded"}


def test_prediction_rejects_unauthenticated_body_before_parsing(client):
    response = client.post(
        "/inference/predict/00000000-0000-0000-0000-000000000000",
        content=b"{" + b"x" * (api.MAX_API_BODY_BYTES + 1),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 401


def test_prediction_body_stream_has_an_absolute_deadline(monkeypatch):
    class SlowRequest:
        headers = {}

        async def stream(self):
            await asyncio.sleep(0.02)
            yield b"{}"

    monkeypatch.setattr(api, "MAX_API_BODY_TIMEOUT_SECONDS", 0.001)

    with pytest.raises(api.HTTPException) as captured:
        asyncio.run(api._read_limited_json(SlowRequest()))

    assert captured.value.status_code == 408


def test_prediction_rows_reject_non_finite_numbers():
    with pytest.raises(api.HTTPException, match="Nested or oversized"):
        api._prediction_rows([{"value": float("nan")}])


def test_prediction_schema_failure_is_metered_and_returns_422(monkeypatch, client):
    class Get:
        async def aio(self, **_kwargs):
            return {
                "invalid_input": True,
                "latency_ms": 12,
                "aggregate": {"row_count": 1, "error": "invalid_input"},
            }

    class Cancel:
        async def aio(self, **_kwargs):
            return None

    class Spawn:
        async def aio(self, _request):
            return SimpleNamespace(get=Get(), cancel=Cancel())

    recorded = []
    monkeypatch.setattr(
        api,
        "_reserve_prediction_request",
        lambda *_args: (42, {"model_version_id": "model-1"}),
    )
    monkeypatch.setattr(
        modal.Function,
        "from_name",
        lambda *_args, **_kwargs: SimpleNamespace(spawn=Spawn()),
    )
    monkeypatch.setattr(api, "_claim_prediction_request", lambda *_args: None)
    monkeypatch.setattr(
        api,
        "_record_prediction_usage",
        lambda *args: recorded.append(args),
    )

    response = client.post(
        "/inference/predict/deployment-1",
        json=[{"feature": "wrong type"}],
        headers={"authorization": "Bearer ksm_live_test"},
    )

    assert response.status_code == 422
    assert recorded == [
        (42, "failed", 12, False, {"row_count": 1, "error": "invalid_input"})
    ]


def test_browse_dataset_forwards_bounded_server_side_controls(monkeypatch, client):
    captured = {}
    monkeypatch.setattr(
        api,
        "get_dataset",
        lambda *_args: {
            "status": "ready",
            "dataset_columns": [{"name": "segment"}, {"name": "revenue"}],
        },
    )
    monkeypatch.setattr(
        api,
        "get_normalized_signed_url",
        lambda *_args: "https://storage.test/dataset.parquet?token=signed",
    )
    monkeypatch.setattr(
        api,
        "browse_dataset",
        lambda path, columns, **controls: (
            captured.update(path=str(path), columns=columns, **controls)
            or {
                "total_rows": 1,
                "offset": controls["offset"],
                "limit": controls["limit"],
                "rows": [{"segment": "enterprise", "revenue": 42}],
            }
        ),
    )

    response = client.get(
        "/datasets/20000000-0000-0000-0000-000000000001/rows",
        params={
            "offset": 20,
            "limit": 20,
            "sort_by": "revenue",
            "sort_order": "desc",
            "filter_column": "segment",
            "filter_value": "enterprise",
        },
    )

    assert response.status_code == 200
    assert response.json()["rows"] == [{"segment": "enterprise", "revenue": 42}]
    assert captured == {
        "path": "https://storage.test/dataset.parquet?token=signed",
        "columns": ["segment", "revenue"],
        "offset": 20,
        "limit": 20,
        "sort_by": "revenue",
        "sort_order": "desc",
        "filter_column": "segment",
        "filter_value": "enterprise",
    }


def test_browse_dataset_falls_back_when_remote_parquet_is_unavailable(
    monkeypatch, client, tmp_path
):
    local = tmp_path / "dataset.parquet"
    local.write_bytes(b"parquet")
    calls = []
    monkeypatch.setattr(
        api,
        "get_dataset",
        lambda *_args: {
            "status": "ready",
            "dataset_columns": [{"name": "id"}],
        },
    )
    monkeypatch.setattr(
        api, "get_normalized_signed_url", lambda *_args: "https://storage.test/file"
    )

    class Download:
        name = str(local)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(api, "download_normalized", lambda *_args: Download())

    def browse(path, _columns, **_controls):
        calls.append(str(path))
        if str(path).startswith("https://"):
            raise api.DatasetRemoteAccessError("httpfs unavailable")
        return {"total_rows": 1, "offset": 0, "limit": 100, "rows": [{"id": 1}]}

    monkeypatch.setattr(api, "browse_dataset", browse)

    response = client.get("/datasets/20000000-0000-0000-0000-000000000001/rows")

    assert response.status_code == 200
    assert response.json()["rows"] == [{"id": 1}]
    assert calls == ["https://storage.test/file", str(local)]


def test_run_query_surfaces_backend_failures(monkeypatch, client):
    def unavailable(_version_id, _user_id):
        raise RuntimeError("Supabase unavailable")

    monkeypatch.setattr(api, "download_normalized", unavailable)
    response = TestClient(api.app, raise_server_exceptions=False).post(
        "/datasets/00000000-0000-0000-0000-000000000000/query",
        json={"sql": "SELECT 1"},
    )

    assert response.status_code == 500


def test_agent_chat_streams_ndjson(monkeypatch, client):
    access = []
    monkeypatch.setattr(
        api,
        "get_dataset",
        lambda _version_id, _user_id, **options: (
            access.append(options)
            or {
                "status": "ready",
                "datasets": {"project_id": "project-1"},
            }
        ),
    )

    async def stream(_version_id, _user_id, _project_id, _prompt):
        yield {"type": "thread", "thread_id": "thread-1"}
        yield {"type": "delta", "content": "Hello"}
        yield {
            "type": "done",
            "message": {"id": 1, "role": "assistant", "content": "Hello"},
        }

    monkeypatch.setattr(api, "stream_dataset_chat", stream)
    response = client.post(
        "/datasets/version-1/chat",
        json={"message": "Summarize this dataset"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert access == [{"write": True}]
    assert response.text.splitlines() == [
        '{"type": "thread", "thread_id": "thread-1"}',
        '{"type": "delta", "content": "Hello"}',
        '{"type": "done", "message": {"id": 1, "role": "assistant", "content": "Hello"}}',
    ]


def test_agent_chat_requires_workspace_write_access(monkeypatch, client):
    def denied(*_args, **_kwargs):
        raise WorkspacePermissionError("denied")

    monkeypatch.setattr(api, "get_dataset", denied)

    response = client.post(
        "/datasets/version-1/chat",
        json={"message": "Summarize this dataset"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Workspace write access is required"}


def test_delete_agent_chat(monkeypatch, client):
    captured = {}

    def delete_thread(version_id, user_id):
        captured.update(version_id=version_id, user_id=user_id)

    monkeypatch.setattr(api, "delete_agent_thread", delete_thread)
    response = client.delete("/datasets/version-1/chat")

    assert response.status_code == 204
    assert captured == {"version_id": "version-1", "user_id": USER_ID}


def test_delete_agent_chat_requires_workspace_write_access(monkeypatch, client):
    def denied(*_args):
        raise WorkspacePermissionError("denied")

    monkeypatch.setattr(api, "delete_agent_thread", denied)

    response = client.delete("/datasets/version-1/chat")

    assert response.status_code == 403
    assert response.json() == {"detail": "Workspace write access is required"}
