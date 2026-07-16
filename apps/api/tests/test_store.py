from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from postgrest.exceptions import APIError

from kusama import store
from kusama.store import DatasetNotFoundError


class DatasetVersionQuery:
    def __init__(self, data):
        self.data = data

    def select(self, _columns):
        return self

    def eq(self, _column, _value):
        return self

    def maybe_single(self):
        return self

    def execute(self):
        return SimpleNamespace(data=self.data)


class DatasetClient:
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
    monkeypatch.setattr(
        store, "get_client", lambda: DatasetClient(dataset_for(owner_id))
    )

    result = store.get_dataset("20000000-0000-0000-0000-000000000001", owner_id)

    assert result["datasets"] == {"name": "Customers", "slug": "customers"}


def test_get_dataset_hides_another_users_data(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: DatasetClient(dataset_for("10000000-0000-0000-0000-000000000001")),
    )

    with pytest.raises(DatasetNotFoundError, match="not found"):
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


class FakeStorageBucket:
    def __init__(self, events: list[tuple]):
        self.events = events

    def upload(self, path, *_args):
        self.events.append(("upload", path))

    def remove(self, paths):
        self.events.append(("remove", paths))
        raise RuntimeError("storage cleanup failed")

    def create_signed_url(self, path, expires_in):
        self.events.append(("sign", path, expires_in))
        return {"signedURL": "https://storage.test/normalized.parquet"}


class FakeTable:
    def __init__(self, name: str, events: list[tuple]):
        self.name = name
        self.events = events
        self.operation = None

    def insert(self, *_args):
        self.operation = "insert"
        return self

    def execute(self):
        if self.name == "datasets" and self.operation == "insert":
            raise RuntimeError("database insert failed")
        return self

    def delete(self):
        self.operation = "delete"
        self.events.append(("delete", self.name))
        return self

    def eq(self, *_args):
        return self


class PersistenceClient:
    def __init__(self, events: list[tuple]):
        self.events = events
        self.bucket = FakeStorageBucket(events)

        class Storage:
            def __init__(self, bucket):
                self.bucket = bucket

            def from_(self, _name):
                return self.bucket

        self.storage = Storage(self.bucket)

    def table(self, name):
        return FakeTable(name, self.events)


class FakeResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class EmptyDatasetQuery:
    def select(self, *_args):
        return self

    def eq(self, *_args):
        return self

    def maybe_single(self):
        return self

    def execute(self):
        return SimpleNamespace(data=None)


class EmptyDatasetClient:
    def table(self, _name):
        return EmptyDatasetQuery()


def test_get_dataset_maps_empty_result_to_not_found(monkeypatch):
    monkeypatch.setattr(store, "get_client", lambda: EmptyDatasetClient())

    with pytest.raises(DatasetNotFoundError):
        store.get_dataset(
            "00000000-0000-0000-0000-000000000000",
            "10000000-0000-0000-0000-000000000001",
        )


def test_get_agent_chat_returns_empty_history_when_thread_is_missing(monkeypatch):
    class MissingThreadQuery:
        def select(self, _columns):
            return self

        def eq(self, _column, _value):
            return self

        def maybe_single(self):
            return self

        def execute(self):
            return None

    class MissingThreadClient:
        def table(self, name):
            assert name == "agent_threads"
            return MissingThreadQuery()

    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda _version_id, _user_id: {"status": "ready"},
    )
    monkeypatch.setattr(store, "get_client", lambda: MissingThreadClient())

    assert store.get_agent_chat("version-id", "user-id") == {
        "thread_id": None,
        "messages": [],
    }


def test_agent_thread_lease_uses_database_rpc(monkeypatch):
    calls = []

    class Rpc:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            data = (
                {"model_messages": [{"kind": "request"}]}
                if name == "claim_agent_thread"
                else None
            )
            return Rpc(data)

    monkeypatch.setattr(store, "get_client", Client)

    history = store.claim_agent_thread("thread-1", "lock-1")
    store.release_agent_thread("thread-1", "lock-1")

    assert history == [{"kind": "request"}]
    assert calls == [
        (
            "claim_agent_thread",
            {
                "p_thread_id": "thread-1",
                "p_lock_token": "lock-1",
                "p_lease_seconds": 300,
            },
        ),
        (
            "release_agent_thread",
            {"p_thread_id": "thread-1", "p_lock_token": "lock-1"},
        ),
    ]


def test_agent_history_update_is_scoped_to_lease_token(monkeypatch):
    filters = []

    class Table:
        def update(self, _values):
            return self

        def eq(self, column, value):
            filters.append((column, value))
            return self

        def select(self, _columns):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"id": "thread-1"}])

    class Client:
        def table(self, name):
            assert name == "agent_threads"
            return Table()

    monkeypatch.setattr(store, "get_client", Client)

    store.update_agent_history("thread-1", "lock-1", [{"kind": "response"}])

    assert filters == [("id", "thread-1"), ("lock_token", "lock-1")]


def test_create_pending_attempts_database_cleanup_when_storage_cleanup_fails(
    monkeypatch, tmp_path: Path
):
    events: list[tuple] = []
    monkeypatch.setattr(store, "get_client", lambda: PersistenceClient(events))
    monkeypatch.setattr(store, "get_or_create_project", lambda _user_id: "project-id")
    source = tmp_path / "source.csv"
    source.write_bytes(b"id,value\n1,test\n")

    with pytest.raises(RuntimeError, match="database insert failed"):
        store.create_pending_dataset(
            "Dataset",
            "source.csv",
            source,
            "10000000-0000-0000-0000-000000000001",
        )

    remove_event = next(event for event in events if event[0] == "remove")
    assert remove_event[1] == [events[0][1]]
    assert ("delete", "datasets") in events


def test_download_normalized_streams_signed_url_to_temporary_file(monkeypatch):
    events: list[tuple] = []
    client = PersistenceClient(events)
    payload = b"parquet payload"
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda _version_id, _user_id: {
            "normalized_path": "normalized.parquet",
            "status": "ready",
        },
    )
    monkeypatch.setattr(
        store, "urlopen", lambda *_args, **_kwargs: FakeResponse(payload)
    )

    temporary = store.download_normalized("version-id", "user-id")
    try:
        temporary.seek(0)
        assert temporary.read() == payload
    finally:
        temporary.close()

    assert ("sign", "normalized.parquet", 60) in events


def test_download_normalized_rejects_non_ready_dataset_without_download(
    monkeypatch,
):
    downloads: list[tuple] = []
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda _version_id, _user_id: {
            "normalized_path": "normalized.parquet",
            "status": "processing",
        },
    )
    monkeypatch.setattr(
        store,
        "_download_storage_object",
        lambda *args: downloads.append(args),
    )

    with pytest.raises(ValueError, match="not complete"):
        store.download_normalized("version-id", "user-id")

    assert downloads == []


def test_process_dataset_version_profiles_and_marks_ready(monkeypatch):
    events = []

    class Bucket:
        def upload(self, path, source, options):
            events.append(("upload", path, source.exists(), options["upsert"]))

    class Table:
        def __init__(self, name):
            self.name = name

        def delete(self):
            events.append(("delete", self.name))
            return self

        def insert(self, values):
            events.append(("insert", self.name, values))
            return self

        def update(self, values):
            events.append(("update", self.name, values))
            return self

        def eq(self, *_args):
            return self

        def execute(self):
            return SimpleNamespace(data=[])

    class Client:
        class Storage:
            def from_(self, _bucket):
                return Bucket()

        storage = Storage()

        def table(self, name):
            return Table(name)

    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda _version_id, _user_id: {
            "status": "processing",
            "source_format": "csv",
            "source_path": "source.csv",
            "normalized_path": "normalized.parquet",
        },
    )
    monkeypatch.setattr(
        store,
        "_download_storage_object",
        lambda _path, destination: destination.write_text("id\n1\n"),
    )
    monkeypatch.setattr(store, "get_client", lambda: Client())

    result = store.process_dataset_version("version-id", "user-id")

    assert result == "version-id"
    assert ("upload", "normalized.parquet", True, "true") in events
    ready = next(
        event[2]
        for event in events
        if event[0] == "update" and event[1] == "dataset_versions"
    )
    assert ready["status"] == "ready"
    assert ready["row_count"] == 1
    assert ready["updated_at"]
