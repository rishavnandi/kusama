from types import SimpleNamespace

import pytest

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
