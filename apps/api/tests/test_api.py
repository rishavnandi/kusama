import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from kusama import api
from kusama.auth import authenticated_user_id
from kusama.store import (
    DatasetNotFoundError,
    WorkspaceNotFoundError,
    WorkspacePermissionError,
)

USER_ID = "10000000-0000-0000-0000-000000000001"


@pytest.fixture
def client():
    api.app.dependency_overrides[authenticated_user_id] = lambda: USER_ID
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_uploads_and_queues_csv(monkeypatch, client):
    captured = {}

    def create_pending(name, filename, source, user_id):
        captured.update(
            name=name,
            filename=filename,
            source_exists=source.exists(),
            user_id=user_id,
        )
        return "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f"

    async def enqueue(version_id, user_id):
        captured.update(enqueued_version_id=version_id, enqueued_user_id=user_id)

    monkeypatch.setattr(api, "create_pending_dataset", create_pending)
    monkeypatch.setattr(api, "enqueue_dataset", enqueue)
    response = client.post(
        "/datasets",
        data={"name": "Customer churn"},
        files={"file": ("customers.csv", b"id,churned\n1,true\n2,false\n")},
    )

    assert response.status_code == 202
    assert response.json() == {
        "version_id": "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f",
        "status": "processing",
    }
    assert captured == {
        "name": "Customer churn",
        "filename": "customers.csv",
        "source_exists": True,
        "user_id": USER_ID,
        "enqueued_version_id": "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f",
        "enqueued_user_id": USER_ID,
    }


def test_rejects_unsupported_and_empty_files(client):
    unsupported = client.post("/datasets", files={"file": ("customers.json", b"{}")})
    empty = client.post("/datasets", files={"file": ("customers.csv", b"")})

    assert unsupported.status_code == 400
    assert empty.status_code == 400


def test_direct_upload_intent_and_completion(monkeypatch, client):
    captured = {}
    monkeypatch.setattr(
        api,
        "create_dataset_upload_intent",
        lambda name, filename, size, user_id, key: captured.update(
            name=name, filename=filename, size=size, user_id=user_id, key=key
        )
        or SimpleNamespace(
            version_id="1f4cd7c5-34b8-4b27-98b5-71133ec69f1f",
            upload_path="workspace/dataset/version/original.csv",
            source_format="csv",
            status="processing",
        ),
    )

    def finalize(version_id, user_id):
        captured.update(finalized_version_id=version_id, finalized_user_id=user_id)
        return True

    monkeypatch.setattr(api, "finalize_dataset_upload", finalize)

    async def enqueue(version_id, user_id):
        captured.update(enqueued_version_id=version_id, enqueued_user_id=user_id)

    monkeypatch.setattr(api, "enqueue_dataset", enqueue)

    intent = client.post(
        "/datasets/upload-intents",
        json={
            "filename": "customers.csv",
            "name": "Customer churn",
            "size_bytes": 24,
            "idempotency_key": "upload-key-123456789",
        },
    )
    complete = client.post(
        "/datasets/1f4cd7c5-34b8-4b27-98b5-71133ec69f1f/complete"
    )

    assert intent.status_code == 201
    assert intent.json()["upload_path"].endswith("original.csv")
    assert complete.status_code == 202
    assert captured["key"] == "upload-key-123456789"
    assert captured["user_id"] == USER_ID
    assert captured["finalized_user_id"] == USER_ID
    assert captured["enqueued_version_id"] == intent.json()["version_id"]
    assert captured["enqueued_user_id"] == USER_ID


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

    response = client.post(
        "/datasets/20000000-0000-0000-0000-000000000001/complete"
    )

    assert response.status_code == 404


def test_upload_requires_workspace_write_access(monkeypatch, client):
    def denied(*_args):
        raise WorkspacePermissionError("denied")

    monkeypatch.setattr(api, "create_pending_dataset", denied)
    response = client.post(
        "/datasets",
        files={"file": ("customers.csv", b"id\n1\n")},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Workspace write access is required"}


def test_dataset_routes_require_authentication():
    client = TestClient(api.app)
    response = client.post("/datasets", files={"file": ("customers.csv", b"id\n1\n")})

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


def test_creates_and_activates_projects(monkeypatch, client):
    calls = []
    monkeypatch.setattr(
        api,
        "create_workspace",
        lambda user_id, workspace_name, project_name: calls.append(
            ("workspace", user_id, workspace_name, project_name)
        )
        or "project-1",
    )
    monkeypatch.setattr(
        api,
        "create_project",
        lambda user_id, workspace_id, name: calls.append(
            ("project", user_id, workspace_id, name)
        )
        or "project-2",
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
            access.append(options) or {"status": "ready"}
        ),
    )

    async def stream(_version_id, _user_id, _prompt):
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
