from fastapi.testclient import TestClient

from kusama import api


def test_uploads_and_profiles_csv(monkeypatch):
    captured = {}

    def persist(name, filename, source, normalized, profile):
        captured.update(
            name=name,
            filename=filename,
            normalized_exists=normalized.exists(),
            rows=profile.row_count,
        )
        return "1f4cd7c5-34b8-4b27-98b5-71133ec69f1f"

    monkeypatch.setattr(api, "persist_dataset", persist)
    response = TestClient(api.app).post(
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
    }


def test_rejects_unsupported_and_empty_files():
    client = TestClient(api.app)

    unsupported = client.post(
        "/datasets", files={"file": ("customers.json", b"{}")}
    )
    empty = client.post("/datasets", files={"file": ("customers.csv", b"")})

    assert unsupported.status_code == 400
    assert empty.status_code == 400
