from __future__ import annotations

import json
import logging
import os
from functools import lru_cache

from redis import Redis
from redis.exceptions import RedisError

STREAM_MAXLEN = 2000
logger = logging.getLogger("uvicorn.error")


@lru_cache(maxsize=1)
def _redis() -> Redis | None:
    url = os.environ.get("REDIS_URL")
    return Redis.from_url(url, decode_responses=True) if url else None


def append_run_log(run_id: str, level: str, message: str, **metadata: object) -> None:
    client = _redis()
    if not client:
        return
    try:
        client.xadd(
            f"kusama:run:{run_id}:logs",
            {"level": level, "message": message, "metadata": json.dumps(metadata)},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
    except RedisError:
        logger.warning("Unable to append live logs for run %s", run_id, exc_info=True)


def read_run_logs(run_id: str, after: str = "-", limit: int = 200) -> list[dict]:
    client = _redis()
    if not client:
        return []
    try:
        entries = client.xrange(
            f"kusama:run:{run_id}:logs",
            min=f"({after}" if after != "-" else "-",
            count=min(max(limit, 1), 500),
        )
    except RedisError:
        logger.warning("Unable to read live logs for run %s", run_id, exc_info=True)
        return []
    return [
        {
            "id": entry_id,
            "level": fields["level"],
            "message": fields["message"],
            "metadata": json.loads(fields.get("metadata", "{}")),
        }
        for entry_id, fields in entries
    ]


def delete_run_logs(run_ids: list[str]) -> None:
    client = _redis()
    if not client or not run_ids:
        return
    try:
        keys = [f"kusama:run:{run_id}:logs" for run_id in run_ids]
        for offset in range(0, len(keys), 1000):
            client.delete(*keys[offset : offset + 1000])
    except RedisError as error:
        raise RuntimeError("Workspace live logs could not be deleted") from error
