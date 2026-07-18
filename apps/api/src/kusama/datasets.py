from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import UUID

import duckdb
from pydantic import BaseModel


class DatasetColumn(BaseModel):
    name: str
    type: str
    null_percentage: float
    unique_count: int
    sample: Any | None


class DatasetProfile(BaseModel):
    row_count: int
    column_count: int
    size_bytes: int
    completeness: float
    duplicate_percentage: float
    columns: list[DatasetColumn]
    preview: list[dict[str, Any]]


class DatasetStatistics(BaseModel):
    row_count: int
    column_count: int
    size_bytes: int
    completeness: float
    duplicate_percentage: float
    columns: list[DatasetColumn]


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]


class DatasetQueryError(Exception):
    pass


MAX_DATASET_COLUMNS = 1_000


def _sql_string(value: Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _json_value(value: Any) -> Any:
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    if isinstance(value, (date, datetime, time, timedelta, Decimal, UUID)):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _create_dataset_view(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    source = _sql_string(path)
    if path.suffix.lower() == ".csv":
        relation = (
            f"read_csv({source}, auto_detect = true, sample_size = 20480, "
            "strict_mode = true, null_padding = false, ignore_errors = false)"
        )
    elif path.suffix.lower() == ".parquet":
        relation = f"read_parquet({source})"
    else:
        raise ValueError("Only CSV and Parquet files are supported")
    connection.execute(f"CREATE VIEW dataset AS SELECT * FROM {relation}")


def validate_dataset(source: Path) -> None:
    if source.stat().st_size == 0:
        raise ValueError("Dataset file is empty")
    connection = duckdb.connect()
    try:
        _create_dataset_view(connection, source)
        columns = connection.execute("DESCRIBE dataset").fetchall()
        if not columns:
            raise ValueError("Dataset has no columns")
        if len(columns) > MAX_DATASET_COLUMNS:
            raise ValueError("Dataset has too many columns")
        connection.execute("SELECT count(*) FROM dataset").fetchone()
    finally:
        connection.close()


def normalize_dataset(source: Path, normalized: Path) -> None:
    normalized.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect()
    try:
        _create_dataset_view(connection, source)
        connection.execute(
            f"COPY dataset TO {_sql_string(normalized)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD)"
        )
    finally:
        connection.close()


def profile_normalized_dataset(normalized: Path) -> DatasetStatistics:
    connection = duckdb.connect()
    try:
        _create_dataset_view(connection, normalized)
        row_count = connection.execute("SELECT count(*) FROM dataset").fetchone()[0]
        described = connection.execute("DESCRIBE dataset").fetchall()
        columns: list[DatasetColumn] = []

        for name, data_type, *_ in described:
            identifier = '"' + name.replace('"', '""') + '"'
            null_count, unique_count, sample = connection.execute(
                f"SELECT count(*) FILTER (WHERE {identifier} IS NULL), "
                f"count(DISTINCT {identifier}), "
                f"first({identifier}) FILTER (WHERE {identifier} IS NOT NULL) "
                "FROM dataset"
            ).fetchone()
            columns.append(
                DatasetColumn(
                    name=name,
                    type=data_type,
                    null_percentage=round(
                        (null_count / row_count * 100) if row_count else 0, 2
                    ),
                    unique_count=unique_count,
                    sample=_json_value(sample),
                )
            )

        distinct_count = connection.execute(
            "SELECT count(*) FROM (SELECT DISTINCT * FROM dataset)"
        ).fetchone()[0]
        total_cells = row_count * len(columns)
        null_cells = sum(column.null_percentage / 100 * row_count for column in columns)

        return DatasetStatistics(
            row_count=row_count,
            column_count=len(columns),
            size_bytes=normalized.stat().st_size,
            completeness=round(
                ((total_cells - null_cells) / total_cells * 100)
                if total_cells
                else 100,
                2,
            ),
            duplicate_percentage=round(
                ((row_count - distinct_count) / row_count * 100) if row_count else 0,
                2,
            ),
            columns=columns,
        )
    finally:
        connection.close()


def sample_dataset(normalized: Path, limit: int = 50) -> list[dict[str, Any]]:
    if limit <= 0 or limit > 50:
        raise ValueError("Dataset samples are limited to 50 rows")
    connection = duckdb.connect()
    try:
        _create_dataset_view(connection, normalized)
        column_names = [
            row[0] for row in connection.execute("DESCRIBE dataset").fetchall()
        ]
        rows = connection.execute(f"SELECT * FROM dataset LIMIT {limit}").fetchall()
        return [
            dict(zip(column_names, map(_json_value, row), strict=True))
            for row in rows
        ]
    finally:
        connection.close()


def profile_dataset(source: Path, normalized: Path) -> DatasetProfile:
    normalize_dataset(source, normalized)
    statistics = profile_normalized_dataset(normalized)
    return DatasetProfile(
        **statistics.model_dump(),
        preview=sample_dataset(normalized),
    )


QUERY_TIMEOUT_SECONDS = float(os.environ.get("KUSAMA_QUERY_TIMEOUT_SECONDS", "30"))
QUERY_MEMORY_LIMIT_MB = int(os.environ.get("KUSAMA_QUERY_MEMORY_LIMIT_MB", "256"))
QUERY_TEMP_LIMIT_MB = int(os.environ.get("KUSAMA_QUERY_TEMP_LIMIT_MB", "512"))
QUERY_MAX_RESULT_BYTES = int(
    os.environ.get("KUSAMA_QUERY_MAX_RESULT_BYTES", str(1024 * 1024))
)


def query_dataset(
    normalized: Path,
    sql: str,
    timeout_seconds: float | None = QUERY_TIMEOUT_SECONDS,
    memory_limit_mb: int = QUERY_MEMORY_LIMIT_MB,
    temp_limit_mb: int = QUERY_TEMP_LIMIT_MB,
    max_result_bytes: int = QUERY_MAX_RESULT_BYTES,
) -> QueryResult:
    connection = duckdb.connect()
    timed_out = threading.Event()
    timer = None
    if timeout_seconds is not None:

        def interrupt_query() -> None:
            timed_out.set()
            connection.interrupt()

        timer = threading.Timer(timeout_seconds, interrupt_query)
        timer.daemon = True
        timer.start()
    try:
        if min(memory_limit_mb, temp_limit_mb, max_result_bytes) <= 0:
            raise DatasetQueryError("Query limits must be positive")

        statements = connection.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise DatasetQueryError("Only one read-only SELECT statement is allowed")

        source = _sql_string(normalized)
        connection.execute(f"SET memory_limit = '{memory_limit_mb}MB'")
        connection.execute(f"SET max_temp_directory_size = '{temp_limit_mb}MB'")
        # ponytail: materialize capped uploads so user SQL can run with file/network access off.
        connection.execute(
            f"CREATE TABLE dataset AS SELECT * FROM read_parquet({source})"
        )
        connection.execute("SET enable_external_access = false")
        cursor = connection.execute(sql)
        columns = [description[0] for description in cursor.description]
        rows = []
        result_bytes = len(json.dumps(columns).encode()) + 32
        while True:
            row = cursor.fetchone()
            if row is None:
                break
            if len(rows) >= 1000:
                raise DatasetQueryError("Queries are limited to 1,000 result rows")
            normalized_row = list(map(_json_value, row))
            result_bytes += 1 + len(
                json.dumps(
                    normalized_row,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            )
            if result_bytes > max_result_bytes:
                raise DatasetQueryError("Query result payload is too large")
            rows.append(normalized_row)
        return QueryResult(columns=columns, rows=rows)
    except duckdb.Error as error:
        if timed_out.is_set():
            raise DatasetQueryError("Query timed out") from error
        raise DatasetQueryError(str(error)) from error
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        connection.close()
