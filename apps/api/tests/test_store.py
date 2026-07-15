from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from kusama import store
from kusama.datasets import DatasetProfile
from kusama.store import DatasetNotFoundError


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


class FakeClient:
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
        store.get_dataset("00000000-0000-0000-0000-000000000000")


def test_persist_dataset_attempts_database_cleanup_when_storage_cleanup_fails(
    monkeypatch, tmp_path: Path
):
    events: list[tuple] = []
    monkeypatch.setattr(store, "get_client", lambda: FakeClient(events))
    source = tmp_path / "source.csv"
    normalized = tmp_path / "normalized.parquet"
    source.write_bytes(b"id,value\n1,test\n")
    normalized.write_bytes(b"parquet")

    with pytest.raises(RuntimeError, match="storage cleanup failed"):
        store.persist_dataset(
            "Dataset",
            "source.csv",
            source,
            normalized,
            DatasetProfile(
                row_count=1,
                column_count=0,
                size_bytes=7,
                completeness=100,
                duplicate_percentage=0,
                columns=[],
                preview=[],
            ),
        )

    remove_event = next(event for event in events if event[0] == "remove")
    assert remove_event[1] == [events[0][1], events[1][1]]
    assert ("delete", "datasets") in events


def test_download_normalized_streams_signed_url_to_temporary_file(monkeypatch):
    events: list[tuple] = []
    client = FakeClient(events)
    payload = b"parquet payload"
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda _version_id: {"normalized_path": "normalized.parquet"},
    )
    monkeypatch.setattr(
        store, "urlopen", lambda *_args, **_kwargs: FakeResponse(payload)
    )

    temporary = store.download_normalized("version-id")
    try:
        temporary.seek(0)
        assert temporary.read() == payload
    finally:
        temporary.close()

    assert ("sign", "normalized.parquet", 60) in events
