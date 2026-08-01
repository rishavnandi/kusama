import pytest

from kusama import remote_import


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


class _Response:
    def __init__(self, status=200, headers=None):
        self.status = status
        self.headers = _Headers(headers or {})
        self.closed = False

    def close(self):
        self.closed = True


class _Connection:
    def __init__(self, response):
        self.response = response
        self.requested = None
        self.closed = False

    def request(self, method, path, headers):
        self.requested = (method, path, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


def test_open_uses_the_single_validated_dns_result(monkeypatch):
    resolutions = []

    def resolve(*_args, **_kwargs):
        resolutions.append(True)
        return [(None, None, None, None, ("93.184.216.34", 443))]

    response = _Response()
    connection = _Connection(response)
    pinned = []
    monkeypatch.setattr(remote_import.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(
        remote_import,
        "_connection_for",
        lambda url, address, **_kwargs: pinned.append((url, address)) or connection,
    )

    opened, opened_connection, final_url = remote_import._open_pinned(
        "https://example.com/data.csv"
    )

    assert resolutions == [True]
    assert pinned == [("https://example.com/data.csv", "93.184.216.34")]
    assert opened is response
    assert opened_connection is connection
    assert final_url == "https://example.com/data.csv"


def test_mixed_public_and_private_dns_answers_are_rejected(monkeypatch):
    monkeypatch.setattr(
        remote_import.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (None, None, None, None, ("93.184.216.34", 443)),
            (None, None, None, None, ("127.0.0.1", 443)),
        ],
    )

    with pytest.raises(remote_import.RemoteImportError, match="Private and local"):
        remote_import._open_pinned("https://example.com/data.csv")


def test_redirect_target_is_resolved_and_revalidated(monkeypatch):
    answers = iter(
        [
            [(None, None, None, None, ("93.184.216.34", 443))],
            [(None, None, None, None, ("169.254.169.254", 80))],
        ]
    )
    redirect = _Response(302, {"location": "http://169.254.169.254/data.csv"})
    connection = _Connection(redirect)
    monkeypatch.setattr(
        remote_import.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: next(answers),
    )
    monkeypatch.setattr(
        remote_import, "_connection_for", lambda *_args, **_kwargs: connection
    )

    with pytest.raises(remote_import.RemoteImportError, match="Private and local"):
        remote_import._open_pinned("https://example.com/data.csv")

    assert redirect.closed is True
    assert connection.closed is True


def test_remote_download_has_an_overall_deadline(monkeypatch):
    monkeypatch.setattr(remote_import, "monotonic", lambda: 100.0)

    with pytest.raises(remote_import.RemoteImportError, match="timed out"):
        remote_import._open_pinned("https://example.com/data.csv", deadline=99.0)


def test_response_reads_are_bounded_by_the_absolute_deadline(monkeypatch):
    class Socket:
        timeout = None

        def settimeout(self, value):
            self.timeout = value

    class Response:
        def read1(self, size):
            assert size == 64 * 1024
            return b"data"

    connection = type("Connection", (), {"sock": Socket()})()
    monkeypatch.setattr(remote_import, "monotonic", lambda: 10.0)

    assert remote_import._read_before_deadline(Response(), connection, 10.5) == b"data"
    assert connection.sock.timeout == 0.5
