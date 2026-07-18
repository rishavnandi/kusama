from pathlib import Path

import pytest

from kusama.datasets import (
    DatasetQueryError,
    build_dataset_distributions,
    browse_dataset,
    profile_dataset,
    query_dataset,
    transform_dataset,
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
    assert monthly_charges.minimum == 42.5
    assert monthly_charges.maximum == 79.0
    assert monthly_charges.mean == 60.75
    assert monthly_charges.outlier_percentage == 0
    assert profile.health_status == "warning"


def test_distribution_artifact_is_bounded_and_marks_partial_profiles(
    profiled_dataset,
):
    _, normalized = profiled_dataset

    artifact = build_dataset_distributions(normalized, max_columns=2, top_values=2)

    assert artifact["status"] == "partial"
    assert len(artifact["columns"]) == 2
    assert all(len(column["values"]) <= 2 for column in artifact["columns"])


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

    result = query_dataset(
        normalized,
        "SELECT repeat('x', 100) AS value FROM dataset LIMIT 1",
        max_result_bytes=32,
    )

    assert result.rows == []
    assert result.truncated is True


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


def test_browse_dataset_pages_sorts_and_filters_server_side(profiled_dataset):
    _, normalized = profiled_dataset

    page = browse_dataset(
        normalized,
        ["customer_id", "churned", "monthly_charges", "segment"],
        offset=0,
        limit=1,
        sort_by="monthly_charges",
        sort_order="desc",
        filter_column="segment",
        filter_value="enterprise",
    )

    assert page.total_rows == 2
    assert page.offset == 0
    assert page.limit == 1
    assert page.rows == [
        {
            "customer_id": "c_2",
            "churned": True,
            "monthly_charges": 79.0,
            "segment": "enterprise",
        }
    ]


def test_browse_dataset_rejects_unknown_columns_and_unbounded_pages(
    profiled_dataset,
):
    _, normalized = profiled_dataset

    with pytest.raises(DatasetQueryError, match="Unknown sort column"):
        browse_dataset(normalized, ["customer_id"], sort_by="missing")
    with pytest.raises(DatasetQueryError, match="between 1 and 200"):
        browse_dataset(normalized, ["customer_id"], limit=201)


def test_transform_dataset_writes_a_new_parquet_without_mutating_source(
    profiled_dataset, tmp_path
):
    _, normalized = profiled_dataset
    output = tmp_path / "transformed.parquet"

    transform_dataset(
        normalized,
        "SELECT customer_id, monthly_charges FROM dataset WHERE churned",
        output,
    )
    result = query_dataset(output, "SELECT * FROM dataset ORDER BY customer_id")

    assert result.columns == ["customer_id", "monthly_charges"]
    assert result.rows == [["c_2", 79.0], ["c_3", None]]
    with pytest.raises(DatasetQueryError, match="read-only SELECT"):
        transform_dataset(normalized, "DELETE FROM dataset", output)
