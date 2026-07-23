import pytest

from kusama import remote_execution


def test_modal_wrapper_persists_result_before_wakeup(monkeypatch):
    events = []
    monkeypatch.setattr(
        remote_execution,
        "_finish",
        lambda token, status, result, runtime, error=None: events.append(
            ("finish", token, status, result, runtime, error)
        ),
    )
    monkeypatch.setattr(
        remote_execution,
        "_notify",
        lambda token: events.append(("notify", token)),
    )

    @remote_execution.reports_remote_completion
    def worker(run):
        return {"artifacts": [], "runtime_ms": 25}

    result = worker(
        {
            "id": "run-1",
            "command_type": "training.start",
            "command_payload": {},
            "_remote_completion_token": "token-1",
        }
    )

    assert result["provenance"]["run_id"] == "run-1"
    assert events[0][0:3] == ("finish", "token-1", "succeeded")
    assert events[1] == ("notify", "token-1")


def test_modal_wrapper_persists_generic_failure_and_reraises(monkeypatch):
    finished = []
    monkeypatch.setattr(
        remote_execution,
        "_finish",
        lambda *values: finished.append(values),
    )
    monkeypatch.setattr(remote_execution, "_notify", lambda *_args: None)

    @remote_execution.reports_remote_completion
    def worker(_resource):
        raise RuntimeError("private provider detail")

    with pytest.raises(RuntimeError, match="private provider detail"):
        worker({"version_id": "version-1", "_remote_completion_token": "token-1"})

    assert finished[0][1] == "failed"
    assert finished[0][4] == remote_execution.REMOTE_FAILURE_MESSAGE
