from types import SimpleNamespace

import pytest
from pydantic_ai.models.test import TestModel

from kusama import agent
from kusama.datasets import DatasetQueryError


@pytest.fixture(autouse=True)
def agent_thread_lease(monkeypatch):
    monkeypatch.setattr(
        agent,
        "claim_agent_thread",
        lambda _thread_id, _lock_token: [],
    )
    monkeypatch.setattr(
        agent,
        "release_agent_thread",
        lambda _thread_id, _lock_token: None,
    )
    monkeypatch.setattr(
        agent,
        "reserve_agent_usage",
        lambda _user_id, _project_id, _version_id: {
            "id": "reservation-1",
            "max_seconds": 30,
            "remaining_tokens": 50_000,
        },
    )
    monkeypatch.setattr(agent, "settle_agent_usage", lambda *_args: None)


def test_run_dataset_sql_returns_correction_guidance(monkeypatch):
    completed = []
    failed = []

    class Normalized:
        name = "/tmp/normalized.parquet"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(
        agent,
        "download_normalized",
        lambda _version_id, _user_id: Normalized(),
    )

    def fail_query(*_args, **_kwargs):
        raise DatasetQueryError("Table with name train does not exist")

    monkeypatch.setattr(agent, "query_dataset", fail_query)
    monkeypatch.setattr(
        agent,
        "submit_command",
        lambda *_args: {"id": "run-1", "status": "queued"},
    )
    monkeypatch.setattr(agent, "start_run", lambda _run_id: None)
    monkeypatch.setattr(
        agent,
        "complete_analysis_run",
        lambda *args: completed.append(args),
    )
    monkeypatch.setattr(agent, "fail_run", lambda *args: failed.append(args))

    result = agent.run_dataset_sql(
        SimpleNamespace(
            deps=agent.DatasetAgentDeps(
                version_id="50000000-0000-0000-0000-000000000001",
                user_id="user-1",
                project_id="30000000-0000-0000-0000-000000000001",
            )
        ),
        "SELECT * FROM train",
    )

    assert result == {
        "error": "Table with name train does not exist",
        "run_id": "run-1",
        "hint": (
            "The only available SQL table is `dataset`. Correct the query "
            "to use FROM dataset and retry."
        ),
    }
    assert completed == []
    assert failed == [
        (
            "run-1",
            "invalid_sql",
            "The analysis query could not be completed.",
        )
    ]


def test_training_tool_creates_approval_request(monkeypatch):
    captured = []
    monkeypatch.setattr(
        agent,
        "submit_command",
        lambda submission, user_id: (
            captured.append((submission, user_id))
            or {"id": "run-1", "status": "waiting_approval"}
        ),
    )
    ctx = SimpleNamespace(
        deps=agent.DatasetAgentDeps(
            version_id="50000000-0000-0000-0000-000000000001",
            user_id="user-1",
            project_id="30000000-0000-0000-0000-000000000001",
        )
    )

    result = agent.request_model_training(
        ctx,
        target="churned",
        name="Churn model",
    )

    assert result == {
        "run_id": "run-1",
        "status": "waiting_approval",
        "approval_required": True,
    }
    assert captured[0][0].command.approved is False


def test_list_selected_dataset_runs_reports_only_selected_dataset(monkeypatch):
    monkeypatch.setattr(
        agent,
        "get_product_studio",
        lambda _user_id, _project_id: {
            "runs": [
                {
                    "id": "run-1",
                    "command_type": "training.start",
                    "status": "running",
                    "command_payload": {
                        "dataset_version_id": "version-1",
                        "name": "Churn model",
                        "config": {"target": "churned", "primary_metric": "f1"},
                    },
                    "created_at": "2026-07-31T00:00:00Z",
                },
                {
                    "id": "run-2",
                    "command_type": "training.start",
                    "status": "succeeded",
                    "command_payload": {"dataset_version_id": "other-version"},
                },
            ]
        },
    )

    result = agent.list_selected_dataset_runs(
        SimpleNamespace(
            deps=agent.DatasetAgentDeps(
                version_id="version-1",
                user_id="user-1",
                project_id="project-1",
            )
        )
    )

    assert result == [
        {
            "run_id": "run-1",
            "command_type": "training.start",
            "status": "running",
            "name": "Churn model",
            "target": "churned",
            "primary_metric": "f1",
            "created_at": "2026-07-31T00:00:00Z",
            "started_at": None,
            "completed_at": None,
            "failure_category": None,
            "error_message": None,
        }
    ]


def test_get_project_run_context_reports_verified_selected_state(monkeypatch):
    monkeypatch.setattr(
        agent,
        "get_product_studio",
        lambda _user_id, _project_id: {
            "runs": [
                {
                    "id": "run-1",
                    "command_type": "training.start",
                    "status": "running",
                    "command_payload": {
                        "dataset_version_id": "version-1",
                        "name": "Churn model",
                        "config": {"target": "churned", "primary_metric": "f1"},
                    },
                },
                {
                    "id": "run-2",
                    "command_type": "training.start",
                    "status": "waiting_approval",
                    "command_payload": {
                        "dataset_version_id": "other-version",
                    },
                },
            ]
        },
    )

    result = agent.get_project_run_context(
        SimpleNamespace(
            deps=agent.DatasetAgentDeps(
                version_id="version-1",
                user_id="user-1",
                project_id="project-1",
            )
        )
    )

    assert result["selected_dataset_version_id"] == "version-1"
    assert [run["run_id"] for run in result["active_runs"]] == ["run-1"]
    assert result["pending_approval_runs"] == []


def test_build_agent_prompt_includes_verified_state_for_contextual_turns():
    context = {
        "selected_dataset_version_id": "version-1",
        "active_runs": [{"run_id": "run-1", "status": "running"}],
    }

    prompt = agent._build_agent_prompt("What training is running?", context)

    assert "run-1" in prompt
    assert "read-only data" in prompt
    assert prompt.endswith("Current user request:\nWhat training is running?")


def test_compact_agent_history_keeps_chat_turns_without_tool_transcript():
    history = [
        {
            "kind": "request",
            "parts": [
                {"part_kind": "user-prompt", "content": "Profile the dataset"}
            ],
        },
        {
            "kind": "response",
            "parts": [
                {
                    "part_kind": "tool-call",
                    "tool_name": "run_dataset_sql",
                    "args": {"sql": "SELECT * FROM dataset"},
                }
            ],
        },
        {
            "kind": "request",
            "parts": [
                {
                    "part_kind": "tool-return",
                    "tool_name": "run_dataset_sql",
                    "content": "rows...",
                }
            ],
        },
        {
            "kind": "response",
            "parts": [
                {"part_kind": "text", "content": "The dataset has 891 rows."}
            ],
        },
    ]

    compact = agent._compact_agent_history(history)

    assert compact == [
        {
            "kind": "request",
            "parts": [
                {"part_kind": "user-prompt", "content": "Profile the dataset"}
            ],
        },
        {
            "kind": "response",
            "parts": [
                {"part_kind": "text", "content": "The dataset has 891 rows."}
            ],
        },
    ]


@pytest.mark.anyio
async def test_approval_follow_up_approves_pending_training_in_dataset_chat(
    monkeypatch,
):
    stored_messages = []
    approvals = []
    dispatches = []

    monkeypatch.setattr(
        agent,
        "get_or_create_agent_thread",
        lambda _version_id, _user_id: {"id": "thread-1", "model_messages": []},
    )
    monkeypatch.setattr(
        agent,
        "get_product_studio",
        lambda _user_id, _project_id: {
            "runs": [
                {
                    "id": "run-1",
                    "status": "waiting_approval",
                    "command_type": "training.start",
                    "command_payload": {"dataset_version_id": "version-1"},
                }
            ]
        },
        raising=False,
    )
    monkeypatch.setattr(
        agent,
        "approve_run",
        lambda user_id, run_id, reason: (
            approvals.append((user_id, run_id, reason))
            or {"id": run_id, "project_id": "project-1", "status": "queued"}
        ),
        raising=False,
    )

    async def enqueue(run_id, user_id, project_id):
        dispatches.append((run_id, user_id, project_id))

    monkeypatch.setattr(agent, "enqueue_run", enqueue, raising=False)
    monkeypatch.setattr(
        agent,
        "mark_run_dispatched",
        lambda run_id: dispatches.append(("marked", run_id)),
        raising=False,
    )

    def append(_thread_id, role, content):
        message = {"id": len(stored_messages) + 1, "role": role, "content": content}
        stored_messages.append(message)
        return message

    monkeypatch.setattr(agent, "append_agent_message", append)
    monkeypatch.setattr(agent, "update_agent_history", lambda *_args: None)

    with agent.dataset_agent.override(
        model=TestModel(
            call_tools=[],
            custom_output_text="Training approval recorded.",
        )
    ):
        events = [
            event
            async for event in agent.stream_dataset_chat(
                "version-1", "user-1", "project-1", "approved"
            )
        ]

    assert approvals == [("user-1", "run-1", "Approved in dataset chat")]
    assert dispatches == [
        ("run-1", "user-1", "project-1"),
        ("marked", "run-1"),
    ]
    assert stored_messages[-1] == {
        "id": 2,
        "role": "assistant",
        "content": (
            "Approval recorded. Training run run-1 is now **queued** and has been "
            "dispatched. I will use the run status from Kusama's project state for "
            "any follow-up—no second approval is needed."
        ),
    }
    assert events[-1]["type"] == "done"


@pytest.mark.anyio
async def test_stream_dataset_chat_persists_messages_and_history(monkeypatch):
    stored_messages = []
    stored_history = []

    monkeypatch.setattr(
        agent,
        "get_or_create_agent_thread",
        lambda _version_id, _user_id: {"id": "thread-1", "model_messages": []},
    )

    def append(_thread_id, role, content):
        message = {"id": len(stored_messages) + 1, "role": role, "content": content}
        stored_messages.append(message)
        return message

    monkeypatch.setattr(agent, "append_agent_message", append)
    monkeypatch.setattr(
        agent,
        "update_agent_history",
        lambda _thread_id, _lock_token, messages: stored_history.extend(messages),
    )

    async def in_scope(_prompt, _token_budget, usage):
        usage.update(input_tokens=3, output_tokens=1)
        return True

    monkeypatch.setattr(agent, "request_is_in_scope", in_scope)

    with agent.dataset_agent.override(
        model=TestModel(
            call_tools=[],
            custom_output_text="The dataset is ready to analyze.",
        )
    ):
        events = [
            event
            async for event in agent.stream_dataset_chat(
                "version-1", "user-1", "project-1", "Summarize this dataset"
            )
        ]

    assert events[0] == {"type": "thread", "thread_id": "thread-1"}
    assert events[-1]["type"] == "done"
    assert stored_messages == [
        {"id": 1, "role": "user", "content": "Summarize this dataset"},
        {
            "id": 2,
            "role": "assistant",
            "content": "The dataset is ready to analyze.",
        },
    ]
    assert stored_history


@pytest.mark.anyio
async def test_stream_dataset_chat_refuses_unrelated_programming_requests(monkeypatch):
    stored_messages = []

    monkeypatch.setattr(
        agent,
        "get_or_create_agent_thread",
        lambda _version_id, _user_id: {"id": "thread-1", "model_messages": []},
    )

    def append(_thread_id, role, content):
        message = {"id": len(stored_messages) + 1, "role": role, "content": content}
        stored_messages.append(message)
        return message

    async def out_of_scope(_prompt, _token_budget, usage):
        usage.update(input_tokens=3, output_tokens=1)
        return False

    monkeypatch.setattr(agent, "append_agent_message", append)
    monkeypatch.setattr(agent, "request_is_in_scope", out_of_scope)

    events = [
        event
        async for event in agent.stream_dataset_chat(
            "version-1",
            "user-1",
            "project-1",
            "Give me a Bash script to check whether a string is a palindrome",
        )
    ]

    assert stored_messages == [
        {
            "id": 1,
            "role": "user",
            "content": "Give me a Bash script to check whether a string is a palindrome",
        },
        {"id": 2, "role": "assistant", "content": agent.SCOPE_REFUSAL},
    ]
    assert events == [
        {"type": "thread", "thread_id": "thread-1"},
        {
            "type": "tool-start",
            "tool_call_id": "scope-check",
            "tool": "check_dataset_scope",
        },
        {
            "type": "tool-end",
            "tool_call_id": "scope-check",
            "tool": "check_dataset_scope",
            "status": "success",
        },
        {"type": "delta", "content": agent.SCOPE_REFUSAL},
        {
            "type": "done",
            "message": {"id": 2, "role": "assistant", "content": agent.SCOPE_REFUSAL},
        },
    ]


@pytest.mark.anyio
async def test_stream_dataset_chat_claims_thread_before_appending(monkeypatch):
    claimed = False

    def get_thread(_version_id, _user_id):
        return {"id": "thread-1", "model_messages": []}

    def claim_thread(_thread_id, _lock_token):
        nonlocal claimed
        claimed = True
        return []

    def append(_thread_id, role, content):
        assert claimed
        return {"id": 1, "role": role, "content": content}

    async def out_of_scope(_prompt, _token_budget, usage):
        usage.update(input_tokens=3, output_tokens=1)
        return False

    monkeypatch.setattr(agent, "get_or_create_agent_thread", get_thread)
    monkeypatch.setattr(agent, "claim_agent_thread", claim_thread)
    monkeypatch.setattr(agent, "request_is_in_scope", out_of_scope)
    monkeypatch.setattr(agent, "append_agent_message", append)

    events = [
        event
        async for event in agent.stream_dataset_chat(
            "version-1", "user-1", "project-1", "Write a shell script"
        )
    ]

    assert events[-1]["type"] == "done"


@pytest.mark.anyio
async def test_stream_dataset_chat_runs_bounded_dataset_tool(monkeypatch):
    stored_messages = []
    monkeypatch.setattr(
        agent,
        "get_or_create_agent_thread",
        lambda _version_id, _user_id: {"id": "thread-1", "model_messages": []},
    )
    monkeypatch.setattr(
        agent,
        "get_dataset",
        lambda _version_id, _user_id: {
            "datasets": {"name": "Customers"},
            "status": "ready",
            "row_count": 2,
            "column_count": 1,
            "completeness": 100,
            "duplicate_percentage": 0,
            "dataset_columns": [],
            "preview": [{"id": 1}, {"id": 2}],
        },
    )

    def append(_thread_id, role, content):
        message = {"id": len(stored_messages) + 1, "role": role, "content": content}
        stored_messages.append(message)
        return message

    async def in_scope(_prompt, _token_budget, usage):
        usage.update(input_tokens=3, output_tokens=1)
        return True

    monkeypatch.setattr(agent, "append_agent_message", append)
    monkeypatch.setattr(agent, "update_agent_history", lambda *_args: None)
    monkeypatch.setattr(agent, "request_is_in_scope", in_scope)

    with agent.dataset_agent.override(model=TestModel(call_tools=["inspect_dataset"])):
        events = [
            event
            async for event in agent.stream_dataset_chat(
                "version-1", "user-1", "project-1", "Summarize this dataset"
            )
        ]

    assert any(
        event.get("type") == "tool-start" and event.get("tool") == "inspect_dataset"
        for event in events
    )
    assert stored_messages[-1]["role"] == "assistant"


@pytest.mark.anyio
async def test_stream_dataset_chat_releases_database_lease_on_error(monkeypatch):
    released = []
    monkeypatch.setattr(
        agent,
        "get_or_create_agent_thread",
        lambda _version_id, _user_id: {"id": "thread-1", "model_messages": []},
    )
    monkeypatch.setattr(
        agent,
        "release_agent_thread",
        lambda thread_id, token: released.append((thread_id, token)),
    )
    monkeypatch.setattr(
        agent,
        "append_agent_message",
        lambda _thread_id, role, content: {"role": role, "content": content},
    )

    async def fail_scope_check(_prompt, _token_budget, _usage):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(agent, "request_is_in_scope", fail_scope_check)

    with pytest.raises(RuntimeError, match="provider unavailable"):
        async for _event in agent.stream_dataset_chat(
            "version-1", "user-1", "project-1", "Summarize the dataset"
        ):
            pass

    assert len(released) == 1
    assert released[0][0] == "thread-1"
