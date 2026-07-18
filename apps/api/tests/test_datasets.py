from pathlib import Path

import pytest

from kusama.datasets import (
    DatasetQueryError,
    profile_dataset,
    query_dataset,
    validate_dataset,
)


@pytest.fixture
def profiled_dataset(tmp_path: Path):
    source = tmp_path / "customers.csv"
    source.write_text(
        "customer_id,churned,monthly_charges,segment\n"
        "c_1,false,42.5,small\n"
        "c_2,true,79.0,enterprise\n"
        "c_3,true,,enterprise\n",
        encoding="utf-8",
    )
    normalized = tmp_path / "normalized.parquet"
    return profile_dataset(source, normalized), normalized


def test_profiles_csv_and_writes_normalized_parquet(profiled_dataset):
    profile, normalized = profiled_dataset

    assert normalized.exists()
    assert profile.row_count == 3
    assert profile.column_count == 4
    assert profile.preview[0]["customer_id"] == "c_1"
    assert profile.completeness == pytest.approx(91.67, abs=0.01)

    monthly_charges = next(
        column for column in profile.columns if column.name == "monthly_charges"
    )
    assert monthly_charges.null_percentage == pytest.approx(33.33, abs=0.01)
    assert monthly_charges.unique_count == 2


def test_query_dataset_allows_selects_and_rejects_mutations(profiled_dataset):
    _, normalized = profiled_dataset

    result = query_dataset(
        normalized,
        "SELECT segment, count(*) AS customers "
        "FROM dataset GROUP BY segment ORDER BY customers DESC",
    )

    assert result.columns == ["segment", "customers"]
    assert result.rows[0] == ["enterprise", 2]

    with pytest.raises(DatasetQueryError, match="read-only SELECT"):
        query_dataset(normalized, "DELETE FROM dataset")

    with pytest.raises(DatasetQueryError, match="file system operations are disabled"):
        query_dataset(normalized, "SELECT * FROM read_csv('/etc/passwd')")


def test_dataset_query_error_is_not_a_value_error():
    assert not issubclass(DatasetQueryError, ValueError)


def test_validation_scans_rows_beyond_schema_sample(tmp_path):
    source = tmp_path / "malformed.csv"
    source.write_text(
        "id,name\n"
        + "".join(f"{index},valid\n" for index in range(21_000))
        + "21001,unexpected,extra-column\n",
        encoding="utf-8",
    )

    with pytest.raises(Exception, match="CSV Error"):
        validate_dataset(source)


def test_query_dataset_limits_result_payload(profiled_dataset):
    _, normalized = profiled_dataset

    with pytest.raises(DatasetQueryError, match="result payload"):
        query_dataset(
            normalized,
            "SELECT repeat('x', 100) AS value FROM dataset LIMIT 1",
            max_result_bytes=32,
        )


def test_query_dataset_serializes_nested_duckdb_values(profiled_dataset):
    _, normalized = profiled_dataset

    result = query_dataset(
        normalized,
        "SELECT {'created': DATE '2026-07-16'} AS metadata, "
        "uuid() AS id, INTERVAL '2 days' AS duration",
    )

    assert result.rows[0][0] == {"created": "2026-07-16"}
    assert isinstance(result.rows[0][1], str)
    assert result.rows[0][2] == "2 days, 0:00:00"
