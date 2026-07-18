from hashlib import sha256

from kusama import modal_ingestion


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
