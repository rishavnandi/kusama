from __future__ import annotations

import http.client
import ipaddress
import os
import re
import socket
import ssl
import tempfile
from pathlib import Path
from threading import Timer
from time import monotonic
from urllib.parse import unquote, urljoin, urlparse, urlunparse

from kusama.store import (
    BUCKET,
    DatasetUploadIntent,
    create_dataset_upload_intent,
    get_client,
)


class RemoteImportError(ValueError):
    pass


REMOTE_IMPORT_TIMEOUT_SECONDS = min(
    300, max(10, int(os.environ.get("KUSAMA_REMOTE_IMPORT_TIMEOUT_SECONDS", "60")))
)


def _url_port(value) -> int:
    try:
        return value.port or (443 if value.scheme == "https" else 80)
    except ValueError as error:
        raise RemoteImportError("Dataset link port is invalid") from error


def _public_addresses(hostname: str, port: int) -> list[str]:
    try:
        addresses = {
            info[4][0]
            for info in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        }
    except socket.gaierror as error:
        raise RemoteImportError(
            "The dataset link host could not be resolved"
        ) from error
    if not addresses:
        raise RemoteImportError("The dataset link host could not be resolved")
    for address in addresses:
        if not ipaddress.ip_address(address).is_global:
            raise RemoteImportError("Private and local dataset links are not allowed")
    return sorted(addresses)


def _validate_remote_url(value: str, *, resolve: bool = True) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise RemoteImportError("Only public HTTP(S) dataset links are supported")
    if parsed.username or parsed.password:
        raise RemoteImportError("Dataset links cannot contain embedded credentials")
    if resolve:
        _public_addresses(parsed.hostname, _url_port(parsed))
    return value


def _github_raw_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.hostname not in {"github.com", "www.github.com"}:
        return value
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 5 or parts[2] != "blob":
        return value
    owner, repository, _, reference = parts[:4]
    file_path = "/".join(parts[4:])
    return urlunparse(
        (
            "https",
            "raw.githubusercontent.com",
            f"/{owner}/{repository}/{reference}/{file_path}",
            "",
            parsed.query,
            "",
        )
    )


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, hostname: str, address: str, port: int, timeout: int):
        super().__init__(hostname, port=port, timeout=timeout)
        self._pinned_address = address

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname: str, address: str, port: int, timeout: int):
        super().__init__(
            hostname,
            port=port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
        self._pinned_address = address

    def connect(self) -> None:
        raw_socket = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )
        self.sock = raw_socket
        try:
            self.sock = self._context.wrap_socket(
                raw_socket, server_hostname=self.host
            )
        except BaseException:
            raw_socket.close()
            self.sock = None
            raise


def _connection_for(url: str, address: str, timeout: int = 30):
    parsed = urlparse(url)
    port = _url_port(parsed)
    connection_type = (
        _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection
    )
    return connection_type(parsed.hostname, address, port, timeout)


def _abort_connection(connection) -> None:
    sock = getattr(connection, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    connection.close()


def _open_pinned(url: str, max_redirects: int = 3, deadline: float | None = None):
    current_url = url
    if deadline is None:
        deadline = monotonic() + REMOTE_IMPORT_TIMEOUT_SECONDS
    for redirect_count in range(max_redirects + 1):
        if monotonic() >= deadline:
            raise RemoteImportError("The remote dataset download timed out")
        _validate_remote_url(current_url, resolve=False)
        parsed = urlparse(current_url)
        port = _url_port(parsed)
        addresses = _public_addresses(parsed.hostname, port)
        response = None
        connection = None
        last_error = None
        for address in addresses:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            connection = _connection_for(
                current_url, address, timeout=max(1, min(10, int(remaining)))
            )
            path = parsed.path or "/"
            if parsed.params:
                path += ";" + parsed.params
            if parsed.query:
                path += "?" + parsed.query
            host = parsed.hostname
            if ":" in host:
                host = f"[{host}]"
            default_port = 443 if parsed.scheme == "https" else 80
            if port != default_port:
                host += f":{port}"
            deadline_timer = Timer(max(0.1, remaining), _abort_connection, [connection])
            deadline_timer.daemon = True
            deadline_timer.start()
            try:
                connection.request(
                    "GET",
                    path,
                    headers={
                        "Host": host,
                        "User-Agent": "Kusama dataset importer/1.0",
                        "Accept-Encoding": "identity",
                    },
                )
                response = connection.getresponse()
                break
            except (OSError, ssl.SSLError, http.client.HTTPException) as error:
                last_error = error
                connection.close()
                response = None
            finally:
                deadline_timer.cancel()
        if response is None:
            if monotonic() >= deadline:
                raise RemoteImportError("The remote dataset download timed out")
            raise RemoteImportError(
                "The remote dataset could not be downloaded"
            ) from last_error

        if response.status in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            response.close()
            connection.close()
            if not location or redirect_count >= max_redirects:
                raise RemoteImportError("The dataset link redirected too many times")
            current_url = urljoin(current_url, location)
            continue
        if response.status < 200 or response.status >= 300:
            response.close()
            connection.close()
            raise RemoteImportError(
                f"The remote dataset returned HTTP {response.status}"
            )
        return response, connection, current_url
    raise RemoteImportError("The dataset link redirected too many times")


def _filename(response, url: str) -> str:
    content_disposition = response.headers.get("content-disposition", "")
    match = re.search(
        r"filename\*?=(?:UTF-8''|\")?([^\";]+)", content_disposition, re.IGNORECASE
    )
    candidate = (
        unquote(match.group(1).strip('"')) if match else Path(urlparse(url).path).name
    )
    candidate = Path(candidate).name
    extension = Path(candidate).suffix.lower()
    if extension not in {".csv", ".parquet"}:
        raise RemoteImportError("The link must point to a CSV or Parquet file")
    return candidate


def _read_before_deadline(response, connection, deadline: float) -> bytes:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise RemoteImportError("The remote dataset download timed out")
    if connection.sock is not None:
        connection.sock.settimeout(max(0.1, min(1.0, remaining)))
    try:
        # read1 performs at most one underlying socket read, so a slow-drip peer
        # cannot keep a larger buffered read alive beyond the absolute deadline.
        return response.read1(64 * 1024)
    except TimeoutError as error:
        raise RemoteImportError("The remote dataset download timed out") from error


def upload_remote_dataset(
    url: str,
    name: str | None,
    user_id: str,
    idempotency_key: str,
    dataset_id: str | None,
    max_bytes: int,
) -> DatasetUploadIntent:
    url = _github_raw_url(url)
    temporary_path: str | None = None
    response = None
    connection = None
    try:
        deadline = monotonic() + REMOTE_IMPORT_TIMEOUT_SECONDS
        response, connection, final_url = _open_pinned(url, deadline=deadline)
        try:
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError as error:
                    raise RemoteImportError(
                        "Remote dataset has an invalid size"
                    ) from error
                if declared_size < 0:
                    raise RemoteImportError("Remote dataset has an invalid size")
                if declared_size > max_bytes:
                    raise RemoteImportError(
                        f"Remote dataset exceeds the {max_bytes} byte upload limit"
                    )
            filename = _filename(response, final_url)
            extension = Path(filename).suffix.lower()
            with tempfile.NamedTemporaryFile(
                prefix="kusama-remote-", suffix=extension, delete=False
            ) as temporary:
                temporary_path = temporary.name
                total = 0
                while chunk := _read_before_deadline(response, connection, deadline):
                    total += len(chunk)
                    if total > max_bytes:
                        raise RemoteImportError(
                            f"Remote dataset exceeds the {max_bytes} byte upload limit"
                        )
                    temporary.write(chunk)
        finally:
            response.close()
            connection.close()

        intent = create_dataset_upload_intent(
            (name or Path(filename).stem).strip() or "Dataset",
            filename,
            total,
            user_id,
            idempotency_key,
            dataset_id,
        )
        content_type = (
            "text/csv" if extension == ".csv" else "application/vnd.apache.parquet"
        )
        get_client().storage.from_(BUCKET).upload(
            intent.upload_path,
            Path(temporary_path),
            {"content-type": content_type, "upsert": "true"},
        )
        return intent
    finally:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
