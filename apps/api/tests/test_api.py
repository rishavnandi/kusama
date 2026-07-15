import pytest
from fastapi.testclient import TestClient

from kusama import api
from kusama.auth import authenticated_user_id
from kusama.store import DatasetNotFoundError

USER_ID = "10000000-0000-0000-0000-000000000001"


@pytest.fixture
def client():
    api.app.dependency_overrides[authenticated_user_id] = lambda: USER_ID
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_uploads_and_profiles_csv(monkeypatch, client):
    captured = {}

    def persist(name, filename, source, normalized, profile, user_id):
        captured.update(
            name=name,
            filename=filename,
            normalized_exists=normalized.exists(),
            rows=profile.row_count,
            user_id=user_id,
        )
        return "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f"

    monkeypatch.setattr(api, "persist_dataset", persist)
    response = client.post(
        "/datasets",
        data={"name": "Customer churn"},
        files={"file": ("customers.csv", b"id,churned\n1,true\n2,false\n")},
    )

    assert response.status_code == 201
    assert response.json() == {
        "version_id": "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f"
    }
    assert captured == {
        "name": "Customer churn",
        "filename": "customers.csv",
        "normalized_exists": True,
        "rows": 2,
        "user_id": USER_ID,
    }


def test_rejects_unsupported_and_empty_files(client):
    unsupported = client.post(
        "/datasets", files={"file": ("customers.json", b"{}")}
    )
    empty = client.post("/datasets", files={"file": ("customers.csv", b"")})

    assert unsupported.status_code == 400
    assert empty.status_code == 400


def test_dataset_routes_require_authentication():
    client = TestClient(api.app)
    response = client.post(
        "/datasets", files={"file": ("customers.csv", b"id\n1\n")}
    )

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
