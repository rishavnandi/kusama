from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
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
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    standard_deviation: float | None = None
    outlier_percentage: float | None = None


class DatasetProfile(BaseModel):
    row_count: int
    column_count: int
    size_bytes: int
    completeness: float
    duplicate_percentage: float
    health_status: str
    columns: list[DatasetColumn]
    preview: list[dict[str, Any]]


class DatasetStatistics(BaseModel):
    row_count: int
    column_count: int
    size_bytes: int
    completeness: float
    duplicate_percentage: float
    health_status: str
    columns: list[DatasetColumn]


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False


class DatasetRows(BaseModel):
    total_rows: int
    offset: int
    limit: int
    rows: list[dict[str, Any]]


class DatasetQueryError(Exception):
    pass


class DatasetRemoteAccessError(DatasetQueryError):
    pass


MAX_DATASET_COLUMNS = 1_000
QUERY_TIMEOUT_SECONDS = float(os.environ.get("KUSAMA_QUERY_TIMEOUT_SECONDS", "30"))
PROFILE_TIMEOUT_SECONDS = float(
    os.environ.get("KUSAMA_PROFILE_TIMEOUT_SECONDS", "300")
)
QUERY_MEMORY_LIMIT_MB = int(os.environ.get("KUSAMA_QUERY_MEMORY_LIMIT_MB", "256"))
QUERY_TEMP_LIMIT_MB = int(os.environ.get("KUSAMA_QUERY_TEMP_LIMIT_MB", "512"))
QUERY_MAX_RESULT_BYTES = int(
    os.environ.get("KUSAMA_QUERY_MAX_RESULT_BYTES", str(1024 * 1024))
)
TRANSFORM_MAX_OUTPUT_BYTES = int(
    os.environ.get("KUSAMA_TRANSFORM_MAX_OUTPUT_BYTES", str(50 * 1024 * 1024))
)


@contextmanager
def _bounded_connection(timeout_seconds: float, timeout_message: str):
    connection = duckdb.connect()
    timed_out = threading.Event()

    def interrupt() -> None:
        timed_out.set()
        connection.interrupt()

    timer = threading.Timer(timeout_seconds, interrupt)
    timer.daemon = True
    timer.start()
    try:
        connection.execute(f"SET memory_limit = '{QUERY_MEMORY_LIMIT_MB}MB'")
        connection.execute(
            f"SET max_temp_directory_size = '{QUERY_TEMP_LIMIT_MB}MB'"
        )
        yield connection
    except duckdb.Error as error:
        if timed_out.is_set():
            raise DatasetQueryError(timeout_message) from error
        raise
    finally:
        timer.cancel()
        timer.join()
        connection.close()


def _sql_string(value: Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sql_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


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
    with _bounded_connection(
        PROFILE_TIMEOUT_SECONDS, "Dataset profiling timed out"
    ) as connection:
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
            base_type = data_type.upper().split("(", 1)[0]
            numeric = base_type in {
                "TINYINT",
                "SMALLINT",
                "INTEGER",
                "BIGINT",
                "HUGEINT",
                "UTINYINT",
                "USMALLINT",
                "UINTEGER",
                "UBIGINT",
                "UHUGEINT",
                "FLOAT",
                "DOUBLE",
                "DECIMAL",
                "NUMERIC",
            }
            minimum = maximum = mean = deviation = outlier_percentage = None
            if numeric:
                minimum, maximum, mean, deviation, q1, q3 = connection.execute(
                    f"SELECT min({identifier}), max({identifier}), "
                    f"avg({identifier}), stddev_pop({identifier}), "
                    f"approx_quantile({identifier}, 0.25), "
                    f"approx_quantile({identifier}, 0.75) FROM dataset"
                ).fetchone()
                if q1 is not None and q3 is not None:
                    lower_quartile = float(q1)
                    upper_quartile = float(q3)
                    spread = upper_quartile - lower_quartile
                    outliers = connection.execute(
                        f"SELECT count(*) FROM dataset WHERE {identifier} "
                        "IS NOT NULL AND "
                        f"({identifier} < ? OR {identifier} > ?)",
                        [
                            lower_quartile - 1.5 * spread,
                            upper_quartile + 1.5 * spread,
                        ],
                    ).fetchone()[0]
                    non_null_count = row_count - null_count
                    outlier_percentage = round(
                        (outliers / non_null_count * 100) if non_null_count else 0,
                        2,
                    )
            columns.append(
                DatasetColumn(
                    name=name,
                    type=data_type,
                    null_percentage=round(
                        (null_count / row_count * 100) if row_count else 0, 2
                    ),
                    unique_count=unique_count,
                    sample=_json_value(sample),
                    minimum=float(minimum) if minimum is not None else None,
                    maximum=float(maximum) if maximum is not None else None,
                    mean=round(float(mean), 4) if mean is not None else None,
                    standard_deviation=(
                        round(float(deviation), 4) if deviation is not None else None
                    ),
                    outlier_percentage=outlier_percentage,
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
            health_status=(
                "warning"
                if null_cells > 0
                or distinct_count < row_count
                or any((column.outlier_percentage or 0) > 5 for column in columns)
                else "healthy"
            ),
            columns=columns,
        )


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


def build_dataset_distributions(
    normalized: Path,
    *,
    max_columns: int = 100,
    top_values: int = 10,
) -> dict[str, Any]:
    if max_columns <= 0 or top_values <= 0:
        raise ValueError("Distribution limits must be positive")
    with _bounded_connection(
        PROFILE_TIMEOUT_SECONDS, "Dataset distribution profiling timed out"
    ) as connection:
        _create_dataset_view(connection, normalized)
        described = connection.execute("DESCRIBE dataset").fetchall()
        distributions = []
        for name, data_type, *_ in described[:max_columns]:
            identifier = _sql_identifier(name)
            values = connection.execute(
                f"SELECT CAST({identifier} AS VARCHAR), count(*) "
                f"FROM dataset WHERE {identifier} IS NOT NULL "
                "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT ?",
                [top_values],
            ).fetchall()
            distributions.append(
                {
                    "name": name,
                    "type": data_type,
                    "values": [
                        {"value": value[:256], "count": count}
                        for value, count in values
                    ],
                }
            )
        return {
            "status": "partial" if len(described) > max_columns else "complete",
            "columns": distributions,
        }


def profile_dataset(source: Path, normalized: Path) -> DatasetProfile:
    normalize_dataset(source, normalized)
    statistics = profile_normalized_dataset(normalized)
    return DatasetProfile(
        **statistics.model_dump(),
        preview=sample_dataset(normalized),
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

        _validate_select(connection, sql)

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
        truncated = False
        result_bytes = len(json.dumps(columns).encode()) + 32
        while True:
            row = cursor.fetchone()
            if row is None:
                break
            if len(rows) >= 1000:
                truncated = True
                break
            normalized_row = list(map(_json_value, row))
            result_bytes += 1 + len(
                json.dumps(
                    normalized_row,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            )
            if result_bytes > max_result_bytes:
                truncated = True
                break
            rows.append(normalized_row)
        return QueryResult(columns=columns, rows=rows, truncated=truncated)
    except duckdb.Error as error:
        if timed_out.is_set():
            raise DatasetQueryError("Query timed out") from error
        raise DatasetQueryError(str(error)) from error
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        connection.close()


def _validate_select(connection: duckdb.DuckDBPyConnection, sql: str) -> None:
    statements = connection.extract_statements(sql)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise DatasetQueryError("Only one read-only SELECT statement is allowed")


def transform_dataset(
    normalized: Path,
    sql: str,
    output: Path,
    *,
    timeout_seconds: float | None = QUERY_TIMEOUT_SECONDS,
    memory_limit_mb: int = QUERY_MEMORY_LIMIT_MB,
    temp_limit_mb: int = QUERY_TEMP_LIMIT_MB,
) -> None:
    database = output.with_suffix(".duckdb")
    try:
        connection = duckdb.connect(str(database))
        timed_out = threading.Event()
        timer = None
        if timeout_seconds is not None:

            def interrupt_transform() -> None:
                timed_out.set()
                connection.interrupt()

            timer = threading.Timer(timeout_seconds, interrupt_transform)
            timer.daemon = True
            timer.start()
        try:
            _validate_select(connection, sql)
            connection.execute(f"SET memory_limit = '{memory_limit_mb}MB'")
            connection.execute(
                f"SET max_temp_directory_size = '{temp_limit_mb}MB'"
            )
            connection.execute(
                "CREATE TABLE dataset AS SELECT * FROM "
                f"read_parquet({_sql_string(normalized)})"
            )
            connection.execute("SET enable_external_access = false")
            connection.execute(f"CREATE TABLE transformed AS {sql}")
        except duckdb.Error as error:
            if timed_out.is_set():
                raise DatasetQueryError("Dataset transformation timed out") from error
            raise DatasetQueryError(str(error)) from error
        finally:
            if timer is not None:
                timer.cancel()
                timer.join()
            connection.close()

        writer = duckdb.connect(str(database))
        writer_timed_out = threading.Event()
        writer_timer = None
        if timeout_seconds is not None:

            def interrupt_writer() -> None:
                writer_timed_out.set()
                writer.interrupt()

            writer_timer = threading.Timer(timeout_seconds, interrupt_writer)
            writer_timer.daemon = True
            writer_timer.start()
        try:
            writer.execute(
                f"COPY transformed TO {_sql_string(output)} "
                "(FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        except duckdb.Error as error:
            if writer_timed_out.is_set():
                raise DatasetQueryError("Dataset transformation timed out") from error
            raise DatasetQueryError(str(error)) from error
        finally:
            if writer_timer is not None:
                writer_timer.cancel()
                writer_timer.join()
            writer.close()
        if output.stat().st_size > TRANSFORM_MAX_OUTPUT_BYTES:
            output.unlink(missing_ok=True)
            raise DatasetQueryError("Dataset transformation output is too large")
    finally:
        database.unlink(missing_ok=True)
        database.with_suffix(".duckdb.wal").unlink(missing_ok=True)


def browse_dataset(
    normalized: Path | str,
    columns: list[str],
    *,
    offset: int = 0,
    limit: int = 100,
    sort_by: str | None = None,
    sort_order: str = "asc",
    filter_column: str | None = None,
    filter_value: str | None = None,
    timeout_seconds: float | None = QUERY_TIMEOUT_SECONDS,
) -> DatasetRows:
    if offset < 0:
        raise DatasetQueryError("Dataset row offset cannot be negative")
    if limit < 1 or limit > 200:
        raise DatasetQueryError("Dataset row limit must be between 1 and 200")
    if sort_by is not None and sort_by not in columns:
        raise DatasetQueryError("Unknown sort column")
    if filter_column is not None and filter_column not in columns:
        raise DatasetQueryError("Unknown filter column")
    if sort_order not in {"asc", "desc"}:
        raise DatasetQueryError("Sort order must be asc or desc")

    where = ""
    if filter_column and filter_value:
        where = (
            f" WHERE CAST({_sql_identifier(filter_column)} AS VARCHAR) "
            f"ILIKE {_sql_text('%' + filter_value + '%')}"
        )
    source_ordinal = "__kusama_source_row"
    while source_ordinal in columns:
        source_ordinal = f"_{source_ordinal}"
    order = " ORDER BY "
    if sort_by:
        order += f"{_sql_identifier(sort_by)} {sort_order.upper()} NULLS LAST, "
    order += f"{_sql_identifier(source_ordinal)} ASC"
    connection = duckdb.connect()
    timed_out = threading.Event()
    timer = None
    if timeout_seconds is not None:

        def interrupt_browse() -> None:
            timed_out.set()
            connection.interrupt()

        timer = threading.Timer(timeout_seconds, interrupt_browse)
        timer.daemon = True
        timer.start()
    try:
        connection.execute(f"SET memory_limit = '{QUERY_MEMORY_LIMIT_MB}MB'")
        connection.execute(
            f"SET max_temp_directory_size = '{QUERY_TEMP_LIMIT_MB}MB'"
        )
        connection.execute("SET preserve_insertion_order = true")
        source = (
            _sql_string(normalized)
            if isinstance(normalized, Path)
            else _sql_text(normalized)
        )
        connection.execute(
            "CREATE VIEW dataset AS SELECT *, "
            f"row_number() OVER () - 1 AS {_sql_identifier(source_ordinal)} "
            f"FROM read_parquet({source})"
        )
        total_rows = connection.execute(
            f"SELECT count(*) FROM dataset{where}"
        ).fetchone()[0]
        selected_columns = ", ".join(_sql_identifier(column) for column in columns)
        cursor = connection.execute(
            f"SELECT {selected_columns} FROM dataset{where}{order} "
            f"LIMIT {limit} OFFSET {offset}"
        )
        result_columns = [description[0] for description in cursor.description]
        result_rows: list[dict[str, Any]] = []
        while True:
            result = DatasetRows(
                total_rows=int(total_rows),
                offset=offset,
                limit=limit,
                rows=result_rows,
            )
            payload = json.dumps(
                result.model_dump(mode="json"),
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
            if len(payload) > QUERY_MAX_RESULT_BYTES:
                raise DatasetQueryError("Dataset row payload is too large")
            row = cursor.fetchone()
            if row is None:
                return result
            result_rows.append(
                dict(zip(result_columns, map(_json_value, row), strict=True))
            )
    except duckdb.Error as error:
        if timed_out.is_set():
            raise DatasetQueryError("Dataset browsing timed out") from error
        message = str(error)
        if isinstance(normalized, str) and (
            "httpfs" in message.lower()
            or "http error" in message.lower()
            or "failed to download extension" in message.lower()
        ):
            raise DatasetRemoteAccessError(
                "Remote dataset access is unavailable"
            ) from error
        raise DatasetQueryError(message) from error
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        connection.close()
