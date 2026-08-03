import sys
from types import SimpleNamespace

import pytest

from kusama import modal_product


def test_downloaded_path_must_stay_inside_run_directory(tmp_path):
    download_directory = tmp_path / "downloads"
    download_directory.mkdir()
    expected = download_directory / "dataset.csv"
    expected.write_text("value\n1\n")
    outside = tmp_path / "secret.csv"
    outside.write_text("secret\n")
    escape_link = download_directory / "escape.csv"
    escape_link.symlink_to(outside)

    assert (
        modal_product._find_downloaded_path(
            {"file_path": "dataset.csv"}, download_directory
        )
        == expected
    )
    assert (
        modal_product._find_downloaded_path(
            {"file_path": str(outside)}, download_directory
        )
        is None
    )
    assert (
        modal_product._find_downloaded_path(
            {"file_path": "escape.csv"}, download_directory
        )
        is None
    )


def test_xlsx_missing_row_dimension_is_bounded_and_closed(tmp_path, monkeypatch):
    source = tmp_path / "dataset.xlsx"
    source.write_bytes(b"xlsx")
    workbook = SimpleNamespace(
        worksheets=[SimpleNamespace(max_row=None)],
        closed=False,
    )

    def close():
        workbook.closed = True

    workbook.close = close
    monkeypatch.setitem(
        sys.modules,
        "openpyxl",
        SimpleNamespace(load_workbook=lambda *_args, **_kwargs: workbook),
    )

    modal_product._validate_connector_source(source)

    assert workbook.closed is True


def test_regression_rejects_stratified_split(monkeypatch):
    model_selection = SimpleNamespace(train_test_split=None)
    monkeypatch.setitem(
        sys.modules,
        "sklearn",
        SimpleNamespace(model_selection=model_selection),
    )
    monkeypatch.setitem(sys.modules, "sklearn.model_selection", model_selection)

    with pytest.raises(ValueError, match="does not support stratified"):
        modal_product._split_training_frame(
            object(),
            "target",
            "regression",
            {"split": {"strategy": "stratified"}},
        )


@pytest.mark.parametrize(
    ("requested_timeout", "expected_timeout"),
    [(120, 180), (3600, 3660), (7200, 3660)],
)
def test_requested_compute_adds_isolated_worker_overhead(
    requested_timeout, expected_timeout
):
    options = []
    configured = object()

    class Function:
        def with_options(self, **values):
            options.append(values)
            return configured

    result = modal_product._with_requested_compute(
        Function(),
        {
            "cpu": 4,
            "memory_mb": 16384,
            "gpu": "none",
            "timeout_seconds": requested_timeout,
        },
        timeout_overhead=modal_product.ISOLATED_CHILD_TIMEOUT_OVERHEAD_SECONDS,
    )

    assert result is configured
    assert options == [
        {
            "cpu": 4.0,
            "memory": 16384,
            "gpu": None,
            "timeout": expected_timeout,
        }
    ]


def test_requested_compute_mounts_ephemeral_handoff_volume():
    options = []
    configured = object()
    volume = object()

    class Function:
        def with_options(self, **values):
            options.append(values)
            return configured

    result = modal_product._with_requested_compute(
        Function(),
        {"timeout_seconds": 120},
        volumes={modal_product.ISOLATED_HANDOFF_MOUNT_PATH: volume},
    )

    assert result is configured
    assert options[0]["volumes"] == {
        modal_product.ISOLATED_HANDOFF_MOUNT_PATH: volume
    }


def test_handoff_manifest_syncs_and_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        modal_product, "ISOLATED_HANDOFF_MOUNT_PATH", str(tmp_path)
    )
    artifact = tmp_path / "model.tar.gz"
    artifact.write_bytes(b"model")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(modal_product.subprocess, "run", run)

    manifest = modal_product._handoff_manifest(artifact)

    assert manifest == {
        "model.tar.gz": {
            "size_bytes": 5,
            "checksum_sha256": (
                "9372c470eeadd5ecd9c3c74c2b3cb633"
                "f8e2f2fad799250a0f70d652b6b825e4"
            ),
        }
    }
    assert calls == [
        (["sync", str(tmp_path)], {"check": True, "capture_output": True, "text": True})
    ]


def test_restore_handoff_file_streams_and_validates(tmp_path):
    payload = b"model-bytes"

    class Volume:
        def read_file(self, name):
            assert name == "model.tar.gz"
            yield payload[:4]
            yield payload[4:]

    destination = tmp_path / "model.tar.gz"
    modal_product._restore_handoff_file(
        Volume(),
        {
            "model.tar.gz": {
                "size_bytes": len(payload),
                "checksum_sha256": (
                    "357e5d6fafa34d27360fec24b4326d35"
                    "34905e33c6acdee60198fb078b7b79e5"
                ),
            }
        },
        "model.tar.gz",
        destination,
        100,
    )

    assert destination.read_bytes() == payload


def test_restore_handoff_file_rejects_tampering(tmp_path):
    class Volume:
        def read_file(self, _name):
            yield b"tampered"

    destination = tmp_path / "model.tar.gz"
    with pytest.raises(ValueError, match="integrity"):
        modal_product._restore_handoff_file(
            Volume(),
            {
                "model.tar.gz": {
                    "size_bytes": 8,
                    "checksum_sha256": "0" * 64,
                }
            },
            "model.tar.gz",
            destination,
            100,
        )

    assert not destination.exists()
