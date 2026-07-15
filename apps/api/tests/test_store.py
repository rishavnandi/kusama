from types import SimpleNamespace

import pytest
from postgrest.exceptions import APIError

from kusama import store


class DatasetVersionQuery:
    def __init__(self, data):
        self.data = data

    def select(self, _columns):
        return self

    def eq(self, _column, _value):
        return self

    def single(self):
        return self

    def execute(self):
        return SimpleNamespace(data=self.data)


class FakeClient:
    def __init__(self, data):
        self.data = data

    def table(self, name):
        assert name == "dataset_versions"
        return DatasetVersionQuery(self.data)


def dataset_for(owner_id):
    return {
        "id": "20000000-0000-0000-0000-000000000001",
        "datasets": {
            "name": "Customers",
            "slug": "customers",
            "projects": {"owner_id": owner_id},
        },
        "dataset_columns": [],
    }


def test_get_dataset_allows_only_its_owner(monkeypatch):
    owner_id = "10000000-0000-0000-0000-000000000001"
    monkeypatch.setattr(store, "get_client", lambda: FakeClient(dataset_for(owner_id)))

    result = store.get_dataset("20000000-0000-0000-0000-000000000001", owner_id)

    assert result["datasets"] == {"name": "Customers", "slug": "customers"}


def test_get_dataset_hides_another_users_data(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: FakeClient(dataset_for("10000000-0000-0000-0000-000000000001")),
    )

    with pytest.raises(LookupError, match="not found"):
        store.get_dataset(
            "20000000-0000-0000-0000-000000000001",
            "10000000-0000-0000-0000-000000000002",
        )


class ProjectTable:
    def __init__(self, insert_error):
        self.insert_error = insert_error
        self.operations = []
        self.select_count = 0

    def select(self, _columns):
        self.operations.append("select")
        self.select_count += 1
        return self

    def eq(self, _column, _value):
        return self

    def limit(self, _size):
        return self

    def insert(self, _values):
        self.operations.append("insert")
        return self

    def execute(self):
        if self.operations[-1] == "select":
            data = [] if self.select_count == 1 else [{"id": "project-id"}]
            return SimpleNamespace(data=data)
        raise self.insert_error


class ProjectClient:
    def __init__(self, insert_error):
        self.projects = ProjectTable(insert_error)

    def table(self, name):
        assert name == "projects"
        return self.projects


def test_get_or_create_project_reraises_non_conflict_errors(monkeypatch):
    error = APIError({"code": "42501", "message": "permission denied"})
    client = ProjectClient(error)
    monkeypatch.setattr(store, "get_client", lambda: client)

    with pytest.raises(APIError) as raised:
        store.get_or_create_project("10000000-0000-0000-0000-000000000001")

    assert raised.value is error
    assert client.projects.operations == ["select", "insert"]


def test_get_or_create_project_reselects_after_conflict(monkeypatch):
    error = APIError({"code": "23505", "message": "duplicate key"})
    client = ProjectClient(error)
    monkeypatch.setattr(store, "get_client", lambda: client)

    result = store.get_or_create_project("10000000-0000-0000-0000-000000000001")

    assert result == "project-id"
    assert client.projects.operations == ["select", "insert", "select"]
