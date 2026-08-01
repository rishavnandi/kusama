from hashlib import sha256

import pytest

from kusama import modal_ingestion


def test_modal_image_includes_store_runtime_dependencies():
    assert "redis==8.0.1" in modal_ingestion.MODAL_RUNTIME_PACKAGES


def test_validation_stage_records_source_checksum(monkeypatch):
    payload = b"id,name\n1,Ada\n"
    monkeypatch.setattr(
        modal_ingestion,
        "_dataset_version",
        lambda _version_id: {
            "status": "processing",
            "source_format": "csv",
            "source_path": "source.csv",
            "normalized_path": "normalized.parquet",
            "size_bytes": len(payload),
        },
    )
    monkeypatch.setattr(
        modal_ingestion,
        "download_storage_object",
        lambda _path, destination: destination.write_bytes(payload),
    )

    result = modal_ingestion.execute_ingestion_stage("validate", "version-id")

    assert result == {"source_checksum": sha256(payload).hexdigest()}


def test_normalization_stage_uploads_parquet(monkeypatch):
    payload = b"id,name\n1,Ada\n"
    uploads = []
    monkeypatch.setattr(
        modal_ingestion,
        "_dataset_version",
        lambda _version_id: {
            "status": "processing",
            "source_format": "csv",
            "source_path": "source.csv",
            "normalized_path": "normalized.parquet",
            "size_bytes": len(payload),
            "source_checksum": sha256(payload).hexdigest(),
        },
    )
    monkeypatch.setattr(
        modal_ingestion,
        "download_storage_object",
        lambda _path, destination: destination.write_bytes(payload),
    )
    monkeypatch.setattr(
        modal_ingestion,
        "_upload_normalized",
        lambda path, source: uploads.append((path, source.read_bytes())),
    )

    assert modal_ingestion.execute_ingestion_stage("normalize", "version-id") == {}

    assert uploads[0][0] == "normalized.parquet"
    assert uploads[0][1].startswith(b"PAR1")


def test_normalization_rejects_source_changed_after_validation(monkeypatch):
    payload = b"id,name\n1,Ada\n"
    monkeypatch.setattr(
        modal_ingestion,
        "_dataset_version",
        lambda _version_id: {
            "status": "processing",
            "source_format": "csv",
            "source_path": "source.csv",
            "normalized_path": "normalized.parquet",
            "size_bytes": len(payload),
            "source_checksum": "a" * 64,
        },
    )
    monkeypatch.setattr(
        modal_ingestion,
        "download_storage_object",
        lambda _path, destination: destination.write_bytes(payload),
    )

    with pytest.raises(ValueError, match="changed after validation"):
        modal_ingestion.execute_ingestion_stage("normalize", "version-id")


def test_stage_results_are_bounded_before_returning_to_inngest():
    with pytest.raises(ValueError, match="metadata limit"):
        modal_ingestion._bounded_stage_result({"preview": ["x" * 1_100_000]})


def test_oversized_profile_samples_are_omitted_to_fit_stage_budget():
    result = modal_ingestion._bounded_profile_result(
        {"columns": [{"name": "notes", "sample": "x" * 1_100_000}]}
    )

    assert result["columns"][0]["sample"] is None


def test_transform_result_drops_preview_rows_until_complete_payload_fits(monkeypatch):
    monkeypatch.setattr(modal_ingestion, "MAX_STAGE_RESULT_BYTES", 180)

    result = modal_ingestion._bounded_transform_result(
        {"row_count": 2, "columns": []},
        [{"value": "x" * 80}, {"value": "y" * 80}],
    )

    assert result["profile"]["row_count"] == 2
    assert len(result["preview"]) < 2
