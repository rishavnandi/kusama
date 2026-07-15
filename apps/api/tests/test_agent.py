import pytest
from pydantic_ai.models.test import TestModel

from kusama import agent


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
        lambda _thread_id, messages: stored_history.extend(messages),
    )

    with agent.dataset_agent.override(
        model=TestModel(
            call_tools=[],
            custom_output_text="The dataset is ready to analyze.",
        )
    ):
        events = [
            event
            async for event in agent.stream_dataset_chat(
                "version-1", "user-1", "Summarize this dataset"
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
