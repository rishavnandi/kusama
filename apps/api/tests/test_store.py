from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from kusama import store
from kusama.store import (
    DatasetNotFoundError,
    ExecutionLimitError,
    PlanLimitError,
    ProjectContext,
    WorkspacePermissionError,
)


class DatasetVersionQuery:
    def __init__(self, data, filters=None):
        self.data = data
        self.filters = filters

    def select(self, _columns):
        return self

    def eq(self, column, value):
        if self.filters is not None:
            self.filters.append((column, value))
        return self

    def maybe_single(self):
        return self

    def execute(self):
        return SimpleNamespace(data=self.data)


class DatasetClient:
    def __init__(self, data, role="viewer"):
        self.data = data
        self.role = role
        self.membership_filters = []

    def table(self, name):
        if name == "dataset_versions":
            return DatasetVersionQuery(self.data)
        if name == "workspace_members":
            return DatasetVersionQuery(
                {"role": self.role} if self.role is not None else None,
                self.membership_filters,
            )
        raise AssertionError(f"Unexpected table: {name}")


def dataset_for(workspace_id="30000000-0000-0000-0000-000000000001", archived_at=None):
    return {
        "id": "20000000-0000-0000-0000-000000000001",
        "datasets": {
            "name": "Customers",
            "slug": "customers",
            "projects": {"workspace_id": workspace_id, "archived_at": archived_at},
        },
        "dataset_columns": [],
    }


def test_get_dataset_allows_workspace_members(monkeypatch):
    user_id = "10000000-0000-0000-0000-000000000001"
    client = DatasetClient(dataset_for(), role="viewer")
    monkeypatch.setattr(store, "get_client", lambda: client)

    result = store.get_dataset("20000000-0000-0000-0000-000000000001", user_id)

    assert result["datasets"] == {"name": "Customers", "slug": "customers"}
    assert client.membership_filters == [
        ("workspace_id", "30000000-0000-0000-0000-000000000001"),
        ("user_id", user_id),
    ]


def test_get_dataset_hides_data_from_non_members(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: DatasetClient(dataset_for(), role=None),
    )

    with pytest.raises(DatasetNotFoundError, match="not found"):
        store.get_dataset(
            "20000000-0000-0000-0000-000000000001",
            "10000000-0000-0000-0000-000000000002",
        )


def test_get_dataset_hides_archived_project_resources(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: DatasetClient(dataset_for(archived_at="2026-07-16T00:00:00Z")),
    )

    with pytest.raises(DatasetNotFoundError, match="not found"):
        store.get_dataset(
            "20000000-0000-0000-0000-000000000001",
            "10000000-0000-0000-0000-000000000001",
        )


def test_get_dataset_returns_permission_error_when_viewer_attempts_write(monkeypatch):
    monkeypatch.setattr(
        store, "get_client", lambda: DatasetClient(dataset_for(), role="viewer")
    )

    with pytest.raises(WorkspacePermissionError, match="write access"):
        store.get_dataset(
            "20000000-0000-0000-0000-000000000001",
            "10000000-0000-0000-0000-000000000001",
            write=True,
        )


def test_ensure_personal_project_uses_service_only_provisioning_rpc(monkeypatch):
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(
                data=[
                    {
                        "workspace_id": "workspace-id",
                        "project_id": "project-id",
                        "role": "owner",
                    }
                ]
            )

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    result = store.ensure_personal_project("10000000-0000-0000-0000-000000000001")

    assert result == ProjectContext("workspace-id", "project-id", "owner")
    assert calls == [
        (
            "ensure_personal_project",
            {"p_user_id": "10000000-0000-0000-0000-000000000001"},
        )
    ]


def test_project_context_uses_lightweight_service_rpc(monkeypatch):
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(
                data=[
                    {
                        "workspace_id": "workspace-id",
                        "project_id": "project-id",
                        "role": "owner",
                    }
                ]
            )

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    assert store.get_active_project("user-id") == ProjectContext(
        "workspace-id", "project-id", "owner"
    )
    assert calls == [
        ("ensure_user_project_context", {"p_user_id": "user-id"}),
    ]


def test_get_project_catalog_uses_authorized_service_rpc(monkeypatch):
    calls = []
    catalog = {
        "active": {
            "workspace_id": "workspace-id",
            "workspace_name": "Workspace",
            "project_id": "project-id",
            "project_name": "Project",
            "role": "owner",
        },
        "workspaces": [],
        "datasets": [],
        "analyses": [],
        "activity": [],
        "entitlement": {
            "plan": "free",
            "workspace_limit": 1,
            "project_limit": 1,
            "workspaces_used": 1,
            "projects_used": 1,
        },
    }

    class Rpc:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            if name == "get_project_catalog":
                return Rpc(
                    {
                        key: value
                        for key, value in catalog.items()
                        if key != "entitlement"
                    }
                )
            if name == "get_account_entitlement":
                return Rpc(catalog["entitlement"])
            return Rpc([])

    monkeypatch.setattr(store, "get_client", Client)

    assert store.get_project_catalog("user-id") == catalog
    assert calls == [
        ("get_project_catalog", {"p_user_id": "user-id"}),
        ("get_account_entitlement", {"p_user_id": "user-id"}),
        (
            "list_project_saved_analyses",
            {"p_user_id": "user-id", "p_project_id": "project-id"},
        ),
    ]


def test_project_mutations_map_plan_limit_errors(monkeypatch):
    class Rpc:
        def execute(self):
            from postgrest.exceptions import APIError

            raise APIError(
                {
                    "code": "P0001",
                    "message": "Project plan limit reached",
                    "hint": None,
                    "details": None,
                }
            )

    class Client:
        def rpc(self, _name, _values):
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    with pytest.raises(PlanLimitError, match="Project plan limit reached"):
        store.create_project("user-id", "workspace-id", "Second")


def test_project_mutations_call_scoped_database_functions(monkeypatch):
    calls = []

    class Rpc:
        def __init__(self, data=None):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc("new-project-id" if name.startswith("create_") else None)

    monkeypatch.setattr(store, "get_client", Client)

    assert store.create_workspace("user-id", "Workspace", "Project") == "new-project-id"
    assert store.create_project("user-id", "workspace-id", "Second") == "new-project-id"
    store.activate_project("user-id", "project-id")
    store.rename_project("user-id", "project-id", "Renamed")
    store.archive_project("user-id", "project-id")

    assert calls == [
        (
            "create_workspace_with_project",
            {
                "p_user_id": "user-id",
                "p_workspace_name": "Workspace",
                "p_project_name": "Project",
            },
        ),
        (
            "create_project",
            {
                "p_user_id": "user-id",
                "p_workspace_id": "workspace-id",
                "p_name": "Second",
            },
        ),
        (
            "activate_project",
            {"p_user_id": "user-id", "p_project_id": "project-id"},
        ),
        (
            "rename_project",
            {
                "p_user_id": "user-id",
                "p_project_id": "project-id",
                "p_name": "Renamed",
            },
        ),
        (
            "archive_project",
            {"p_user_id": "user-id", "p_project_id": "project-id"},
        ),
    ]


def test_delete_workspace_removes_storage_before_database_rows(monkeypatch):
    calls = []
    deleted_run_ids = []

    class Rpc:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return SimpleNamespace(data=self.data)

    class StorageBucket:
        def __init__(self, bucket):
            self.bucket = bucket

        def remove(self, paths):
            calls.append(("remove", self.bucket, paths))
            return paths

    class Storage:
        def from_(self, bucket):
            return StorageBucket(bucket)

    class Client:
        storage = Storage()

        def rpc(self, name, values):
            calls.append((name, values))
            if name == "list_workspace_run_ids":
                return Rpc([{"run_id": "run-1"}, {"run_id": "run-2"}])
            if name == "list_workspace_storage_objects":
                return Rpc(
                    [
                        {"bucket_id": "artifacts", "object_path": "p/run/model"},
                        {"bucket_id": "datasets", "object_path": "w/d/v/source"},
                    ]
                )
            return Rpc({"workspace_id": values["p_workspace_id"]})

    monkeypatch.setattr(store, "get_client", Client)
    monkeypatch.setattr(store, "delete_run_logs", deleted_run_ids.extend)

    result = store.delete_workspace(
        "30000000-0000-0000-0000-000000000001", "user-id"
    )

    assert result["workspace_id"] == "30000000-0000-0000-0000-000000000001"
    assert deleted_run_ids == ["run-1", "run-2"]
    assert [call[0] for call in calls] == [
        "list_workspace_run_ids",
        "list_workspace_storage_objects",
        "remove",
        "remove",
        "delete_workspace",
    ]
    assert calls[2][1:] == ("datasets", ["w/d/v/source"])
    assert calls[3][1:] == ("artifacts", ["p/run/model"])


def test_submit_run_maps_workspace_budget_limit(monkeypatch):
    class Rpc:
        def execute(self):
            from postgrest.exceptions import APIError

            raise APIError(
                {
                    "code": "P0001",
                    "message": "Workspace usage budget exceeded",
                    "hint": None,
                    "details": None,
                }
            )

    class Client:
        def rpc(self, _name, _values):
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    with pytest.raises(ExecutionLimitError, match="budget exceeded"):
        store.submit_run(
            "user-id",
            "project-id",
            "training.start",
            {"compute": {}},
            "submission-id",
        )


@pytest.mark.parametrize(
    "operation",
    [
        store.list_remote_completion_outbox,
        store.list_expired_remote_executions,
        store.list_pending_remote_cancellations,
    ],
)
def test_remote_reconciliation_lists_reject_malformed_payloads(
    monkeypatch, operation
):
    class Rpc:
        def execute(self):
            return SimpleNamespace(data=None)

    class Client:
        def rpc(self, _name, _values):
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    with pytest.raises(RuntimeError, match="invalid response"):
        operation()


class FakeStorageBucket:
    def __init__(self, events: list[tuple]):
        self.events = events

    def create_signed_url(self, path, expires_in):
        self.events.append(("sign", path, expires_in))
        return {"signedURL": "https://storage.test/normalized.parquet"}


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


def test_upload_intent_uses_project_scoped_transactional_rpc(monkeypatch):
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(
                data=[
                    {
                        "version_id": "version-id",
                        "dataset_id": "dataset-id",
                        "upload_path": "workspace-id/dataset-id/version-id/original.csv",
                        "source_format": "csv",
                        "status": "processing",
                    }
                ]
            )

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)
    monkeypatch.setattr(
        store,
        "get_active_project",
        lambda _user_id: ProjectContext("workspace-id", "project-id", "owner"),
    )

    intent = store.create_dataset_upload_intent(
        "Dataset",
        "source.csv",
        128,
        "10000000-0000-0000-0000-000000000001",
        "browser-upload-key",
    )

    assert intent.version_id == "version-id"
    assert calls[0][0] == "create_dataset_upload_intent"
    values = calls[0][1]
    assert values["p_workspace_id"] == "workspace-id"
    assert values["p_project_id"] == "project-id"
    assert values["p_upload_key"] != "browser-upload-key"
    assert len(values["p_upload_key"]) == 64


def test_upload_intent_rejects_viewers_before_rpc(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_active_project",
        lambda _user_id: ProjectContext("workspace-id", "project-id", "viewer"),
    )
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: pytest.fail("viewer request reached the database RPC"),
    )

    with pytest.raises(WorkspacePermissionError, match="write access"):
        store.create_dataset_upload_intent(
            "Dataset", "source.csv", 128, "user-id", "browser-upload-key"
        )


def upload_dataset(**overrides):
    dataset = {
        "status": "processing",
        "upload_status": "pending",
        "ingestion_claimed_at": None,
        "ingestion_dispatched_at": None,
        "source_path": "workspace/dataset/version/original.csv",
        "source_format": "csv",
        "size_bytes": 128,
    }
    dataset.update(overrides)
    return dataset


class UploadLifecycleQuery:
    def __init__(self, client, values):
        self.client = client
        self.values = values
        self.filters = []

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def is_(self, column, value):
        self.filters.append((column, value))
        return self

    def select(self, _columns):
        return self

    def execute(self):
        self.client.updates.append((self.values, self.filters))
        self.client.events.append(("update", self.values))
        data = self.client.results.pop(0) if self.client.results else []
        return SimpleNamespace(data=data)


class UploadLifecycleBucket:
    def __init__(self, client, fail_remove=False, object_info=None):
        self.client = client
        self.fail_remove = fail_remove
        self.object_info = object_info or {"size": 128, "content_type": "text/csv"}

    def info(self, path):
        self.client.events.append(("info", path))
        return self.object_info

    def create_signed_url(self, path, expires_in):
        self.client.events.append(("sign", path, expires_in))
        return {"signedURL": "https://storage.test/source.csv"}

    def remove(self, paths):
        self.client.events.append(("remove", paths))
        if self.fail_remove:
            raise RuntimeError("storage cleanup failed")


class UploadLifecycleClient:
    def __init__(self, results, fail_remove=False, object_info=None):
        self.results = list(results)
        self.updates = []
        self.events = []
        self.bucket = UploadLifecycleBucket(self, fail_remove, object_info)

        class Storage:
            def __init__(self, bucket):
                self.bucket = bucket

            def from_(self, name):
                assert name == store.BUCKET
                return self.bucket

        self.storage = Storage(self.bucket)

    def table(self, name):
        assert name == "dataset_versions"
        return self

    def update(self, values):
        return UploadLifecycleQuery(self, values)


def test_finalize_upload_atomically_claims_pending_version(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store, "get_dataset", lambda *_args, **_kwargs: upload_dataset()
    )

    assert store.finalize_dataset_upload("version-id", "user-id") is True

    values, filters = client.updates[0]
    assert values["upload_status"] == "uploaded"
    assert filters == [
        ("id", "version-id"),
        ("status", "processing"),
        ("upload_status", "pending"),
        ("ingestion_claimed_at", "null"),
    ]


def test_finalize_upload_accepts_storage_api_content_type(monkeypatch):
    client = UploadLifecycleClient(
        [[{"id": "version-id"}]],
        object_info={"size": 128, "content_type": "text/csv", "metadata": None},
    )
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store, "get_dataset", lambda *_args, **_kwargs: upload_dataset()
    )

    assert store.finalize_dataset_upload("version-id", "user-id") is True


def test_finalize_upload_retries_dispatch_after_another_request_claims(monkeypatch):
    datasets = iter(
        [
            upload_dataset(),
            upload_dataset(upload_status="uploaded", ingestion_claimed_at="now"),
        ]
    )
    client = UploadLifecycleClient([[]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(store, "get_dataset", lambda *_args, **_kwargs: next(datasets))

    assert store.finalize_dataset_upload("version-id", "user-id") is True


def test_finalize_upload_is_idempotent_when_already_claimed(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda *_args, **_kwargs: upload_dataset(
            upload_status="uploaded",
            ingestion_claimed_at="now",
            ingestion_dispatched_at="now",
        ),
    )
    monkeypatch.setattr(
        store,
        "get_client",
        lambda: pytest.fail("an already claimed upload touched storage"),
    )

    assert store.finalize_dataset_upload("version-id", "user-id") is False


def test_mark_dataset_dispatched_records_recoverable_delivery(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}]])
    monkeypatch.setattr(store, "get_client", lambda: client)

    store.mark_dataset_dispatched("version-id")

    values, filters = client.updates[0]
    assert "ingestion_dispatched_at" in values
    assert filters == [
        ("id", "version-id"),
        ("upload_status", "uploaded"),
    ]


def test_cancel_upload_claims_before_removing_object(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}], [{"id": "version-id"}]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store, "get_dataset", lambda *_args, **_kwargs: upload_dataset()
    )

    assert store.cancel_dataset_upload("version-id", "user-id") is True

    assert client.events == [
        ("update", {"upload_status": "cancelling"}),
        ("remove", ["workspace/dataset/version/original.csv"]),
        (
            "update",
            {
                "status": "failed",
                "upload_status": "cancelled",
                "error_message": "Dataset upload was cancelled.",
            },
        ),
    ]


def test_cancel_upload_does_not_remove_object_after_completion_wins(monkeypatch):
    client = UploadLifecycleClient([[]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store, "get_dataset", lambda *_args, **_kwargs: upload_dataset()
    )

    assert store.cancel_dataset_upload("version-id", "user-id") is False

    assert all(event[0] != "remove" for event in client.events)
    assert len(client.updates) == 1


def test_finalize_upload_fails_cleanly_after_cancellation_wins(monkeypatch):
    datasets = iter([upload_dataset(), upload_dataset(upload_status="cancelling")])
    client = UploadLifecycleClient([[]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(store, "get_dataset", lambda *_args, **_kwargs: next(datasets))

    with pytest.raises(ValueError, match="no longer pending"):
        store.finalize_dataset_upload("version-id", "user-id")


def test_cancel_upload_keeps_recoverable_claim_when_storage_removal_fails(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}]], fail_remove=True)
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store, "get_dataset", lambda *_args, **_kwargs: upload_dataset()
    )

    with pytest.raises(RuntimeError, match="storage cleanup failed"):
        store.cancel_dataset_upload("version-id", "user-id")

    assert client.updates == [
        (
            {"upload_status": "cancelling"},
            [
                ("id", "version-id"),
                ("status", "processing"),
                ("upload_status", "pending"),
                ("ingestion_claimed_at", "null"),
            ],
        )
    ]


def test_cancel_upload_resumes_cleanup_from_cancelling_state(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}]])
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda *_args, **_kwargs: upload_dataset(upload_status="cancelling"),
    )

    assert store.cancel_dataset_upload("version-id", "user-id") is True

    assert client.events[0] == (
        "remove",
        ["workspace/dataset/version/original.csv"],
    )
    assert client.events[1][0] == "update"
    assert client.events[1][1]["upload_status"] == "cancelled"


def test_records_durable_ingestion_progress_and_checksum(monkeypatch):
    client = UploadLifecycleClient([[{"id": "version-id"}], [{"id": "version-id"}]])
    monkeypatch.setattr(store, "get_client", lambda: client)

    store.record_dataset_ingestion_step(
        "version-id",
        "validating",
        20,
        run_id="run-id",
        source_checksum="a" * 64,
    )

    assert client.updates[0][0].keys() == {"ingestion_started_at"}
    assert client.updates[1][0] == {
        "ingestion_step": "validating",
        "ingestion_progress": 20,
        "ingestion_run_id": "run-id",
        "source_checksum": "a" * 64,
    }


def test_finalizes_ingestion_through_transactional_rpc(monkeypatch):
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(data=True)

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)

    store.finalize_dataset_ingestion(
        "version-id",
        {"row_count": 1, "columns": []},
        [{"id": 1}],
    )

    assert calls == [
        (
            "finalize_dataset_ingestion",
            {
                "p_version_id": "version-id",
                "p_profile": {"row_count": 1, "columns": []},
                "p_preview": [{"id": 1}],
            },
        )
    ]


def test_version_upload_intent_targets_existing_dataset(monkeypatch):
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(
                data=[
                    {
                        "version_id": "version-2",
                        "dataset_id": "dataset-id",
                        "upload_path": "workspace/dataset-id/version-2/original.csv",
                        "source_format": "csv",
                        "status": "processing",
                    }
                ]
            )

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return Rpc()

    monkeypatch.setattr(store, "get_client", Client)
    monkeypatch.setattr(
        store,
        "get_active_project",
        lambda _user_id: pytest.fail("version uploads authorize through their dataset"),
    )

    intent = store.create_dataset_upload_intent(
        "Customers",
        "customers.csv",
        128,
        "user-id",
        "upload-key-123456789",
        dataset_id="dataset-id",
    )

    assert intent.version_id == "version-2"
    assert calls[0][0] == "create_dataset_version_upload_intent"
    assert calls[0][1]["p_dataset_id"] == "dataset-id"


def test_cancels_active_ingestion_after_authorization(monkeypatch):
    calls = []

    class Client:
        def rpc(self, name, values):
            calls.append((name, values))
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=True))

    client = Client()
    access = []
    monkeypatch.setattr(store, "get_client", lambda: client)
    monkeypatch.setattr(
        store,
        "get_dataset",
        lambda version_id, user_id, **options: (
            access.append((version_id, user_id, options))
            or upload_dataset(
                failure_category=None,
                ingestion_started_at="2026-07-18T10:00:00+00:00",
            )
        ),
    )

    store.mark_dataset_ingestion_cancelled("version-id", "user-id")

    assert access == [("version-id", "user-id", {"write": True})]
    assert calls == [("cancel_dataset_ingestion", {"p_version_id": "version-id"})]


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
        "download_storage_object",
        lambda *args: downloads.append(args),
    )

    with pytest.raises(ValueError, match="not complete"):
        store.download_normalized("version-id", "user-id")

    assert downloads == []
