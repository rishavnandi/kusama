from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from math import isfinite
import os
import threading
from pathlib import Path
from typing import Any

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


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]


class DatasetQueryError(Exception):
    pass


def _sql_string(value: Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _json_value(value: Any) -> Any:
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    if isinstance(value, (date, datetime, time, Decimal)):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    return value


def _create_dataset_view(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    source = _sql_string(path)
    if path.suffix.lower() == ".csv":
        relation = f"read_csv({source}, auto_detect = true, sample_size = 20480)"
    elif path.suffix.lower() == ".parquet":
        relation = f"read_parquet({source})"
    else:
        raise ValueError("Only CSV and Parquet files are supported")
    connection.execute(f"CREATE VIEW dataset AS SELECT * FROM {relation}")


def profile_dataset(source: Path, normalized: Path) -> DatasetProfile:
    normalized.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect()
    try:
        _create_dataset_view(connection, source)
        row_count = connection.execute("SELECT count(*) FROM dataset").fetchone()[0]
        described = connection.execute("DESCRIBE dataset").fetchall()
        column_names = [row[0] for row in described]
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

        preview_rows = connection.execute("SELECT * FROM dataset LIMIT 50").fetchall()
        preview = [
            dict(zip(column_names, map(_json_value, row), strict=True))
            for row in preview_rows
        ]
        distinct_count = connection.execute(
            "SELECT count(*) FROM (SELECT DISTINCT * FROM dataset)"
        ).fetchone()[0]
        total_cells = row_count * len(columns)
        null_cells = sum(
            column.null_percentage / 100 * row_count for column in columns
        )

        connection.execute(
            f"COPY dataset TO {_sql_string(normalized)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        return DatasetProfile(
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
                ((row_count - distinct_count) / row_count * 100)
                if row_count
                else 0,
                2,
            ),
            columns=columns,
            preview=preview,
        )
    finally:
        connection.close()


QUERY_TIMEOUT_SECONDS = float(
    os.environ.get("KUSAMA_QUERY_TIMEOUT_SECONDS", "30")
)


def query_dataset(
    normalized: Path,
    sql: str,
    timeout_seconds: float | None = QUERY_TIMEOUT_SECONDS,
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
        statements = connection.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise DatasetQueryError("Only one read-only SELECT statement is allowed")

        source = _sql_string(normalized)
        # ponytail: materialize capped uploads so user SQL can run with file/network access off.
        connection.execute(
            f"CREATE TABLE dataset AS SELECT * FROM read_parquet({source})"
        )
        connection.execute("SET enable_external_access = false")
        cursor = connection.execute(sql)
        columns = [description[0] for description in cursor.description]
        rows = [list(map(_json_value, row)) for row in cursor.fetchmany(1001)]
        if len(rows) > 1000:
            raise DatasetQueryError("Queries are limited to 1,000 result rows")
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
