from unittest.mock import Mock

from redis.exceptions import AuthenticationError

from kusama import run_logs


def test_append_run_log_does_not_fail_the_run_when_redis_is_unavailable(monkeypatch):
    client = Mock()
    client.xadd.side_effect = AuthenticationError("invalid credentials")
    monkeypatch.setattr(run_logs, "_redis", lambda: client)

    run_logs.append_run_log("run-1", "info", "started")


def test_read_run_logs_returns_empty_when_redis_is_unavailable(monkeypatch):
    client = Mock()
    client.xrange.side_effect = AuthenticationError("invalid credentials")
    monkeypatch.setattr(run_logs, "_redis", lambda: client)

    assert run_logs.read_run_logs("run-1") == []
