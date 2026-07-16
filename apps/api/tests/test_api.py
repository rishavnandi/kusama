import pytest
from fastapi.testclient import TestClient

from kusama import api
from kusama.auth import authenticated_user_id
from kusama.store import DatasetNotFoundError, WorkspacePermissionError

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
