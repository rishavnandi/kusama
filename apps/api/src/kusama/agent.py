from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator

from pydantic_ai import Agent, ModelMessagesTypeAdapter, RunContext, UsageLimits
from pydantic_core import to_jsonable_python

from kusama.datasets import DatasetQueryError, query_dataset
from kusama.store import (
    append_agent_message,
    download_normalized,
    get_dataset,
    get_or_create_agent_thread,
    list_dataset_versions,
    update_agent_history,
)


@dataclass(frozen=True)
class DatasetAgentDeps:
    version_id: str
    user_id: str


dataset_agent = Agent(
    os.environ.get("KUSAMA_AGENT_MODEL", "openai:gpt-5-mini"),
    deps_type=DatasetAgentDeps,
    defer_model_check=True,
    instructions=(
        "You are Kusama's dataset analyst. Answer only from the selected dataset. "
        "Inspect its schema before making claims and use read-only SQL for quantitative "
        "questions. The SQL tool exposes exactly one table named `dataset`; always use "
        "FROM dataset and never infer a table name from the file name. If a SQL tool "
        "error is returned, correct the query and retry. Explain findings plainly, "
        "mention important caveats, and never invent rows, columns, or statistics."
    ),
)

_thread_locks: dict[str, asyncio.Lock] = {}


def _get_thread_lock(thread_id: str) -> asyncio.Lock:
    return _thread_locks.setdefault(thread_id, asyncio.Lock())


@dataset_agent.tool
def inspect_dataset(ctx: RunContext[DatasetAgentDeps]) -> dict:
    """Return the selected dataset's profile, preview, and column metadata."""
    dataset = get_dataset(ctx.deps.version_id, ctx.deps.user_id)
    return {
        "name": dataset["datasets"]["name"],
        "status": dataset["status"],
        "row_count": dataset["row_count"],
        "column_count": dataset["column_count"],
        "completeness": dataset["completeness"],
        "duplicate_percentage": dataset["duplicate_percentage"],
        "columns": dataset["dataset_columns"],
        "preview": dataset["preview"][:10],
    }


@dataset_agent.tool
def run_dataset_sql(ctx: RunContext[DatasetAgentDeps], sql: str) -> dict:
    """Run read-only SQL against the selected dataset's ``dataset`` table."""
    with download_normalized(ctx.deps.version_id, ctx.deps.user_id) as normalized:
        try:
            return query_dataset(Path(normalized.name), sql).model_dump()
        except DatasetQueryError as error:
            return {
                "error": str(error),
                "hint": (
                    "The only available SQL table is `dataset`. Correct the query "
                    "to use FROM dataset and retry."
                ),
            }


@dataset_agent.tool
def compare_dataset_versions(ctx: RunContext[DatasetAgentDeps]) -> list[dict]:
    """Return profile summaries for every version of the selected dataset."""
    return list_dataset_versions(ctx.deps.version_id, ctx.deps.user_id)


async def stream_dataset_chat(
    version_id: str,
    user_id: str,
    prompt: str,
) -> AsyncIterator[dict]:
    thread = await asyncio.to_thread(
        get_or_create_agent_thread,
        version_id,
        user_id,
    )
    thread_id = thread["id"]
    async with _get_thread_lock(thread_id):
        await asyncio.to_thread(append_agent_message, thread_id, "user", prompt)
        history = ModelMessagesTypeAdapter.validate_python(thread["model_messages"])
        deps = DatasetAgentDeps(version_id=version_id, user_id=user_id)

        yield {"type": "thread", "thread_id": thread_id}
        async with dataset_agent.run_stream(
            prompt,
            deps=deps,
            message_history=history,
            usage_limits=UsageLimits(request_limit=8, tool_calls_limit=8),
        ) as result:
            async for delta in result.stream_text(delta=True):
                yield {"type": "delta", "content": delta}

            output = await result.get_output()
            message = await asyncio.to_thread(
                append_agent_message,
                thread_id,
                "assistant",
                output,
            )
            await asyncio.to_thread(
                update_agent_history,
                thread_id,
                to_jsonable_python(result.all_messages()),
            )
            yield {"type": "done", "message": message}
