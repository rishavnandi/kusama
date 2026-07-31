from __future__ import annotations

import ipaddress
import os
import re
import socket
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from kusama.store import (
    BUCKET,
    DatasetUploadIntent,
    create_dataset_upload_intent,
    get_client,
)


class RemoteImportError(ValueError):
    pass


def _validate_remote_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise RemoteImportError("Only public HTTP(S) dataset links are supported")
    if parsed.username or parsed.password:
        raise RemoteImportError("Dataset links cannot contain embedded credentials")
    try:
        addresses = {
            info[4][0]
            for info in socket.getaddrinfo(
                parsed.hostname, None, type=socket.SOCK_STREAM
            )
        }
    except socket.gaierror as error:
        raise RemoteImportError(
            "The dataset link host could not be resolved"
        ) from error
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            raise RemoteImportError("Private and local dataset links are not allowed")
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


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        _validate_remote_url(new_url)
        return super().redirect_request(request, file, code, message, headers, new_url)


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


def upload_remote_dataset(
    url: str,
    name: str | None,
    user_id: str,
    idempotency_key: str,
    dataset_id: str | None,
    max_bytes: int,
) -> DatasetUploadIntent:
    url = _github_raw_url(url)
    _validate_remote_url(url)
    request = Request(url, headers={"User-Agent": "Kusama dataset importer/1.0"})
    opener = build_opener(_SafeRedirectHandler)
    temporary_path: str | None = None
    try:
        with opener.open(request, timeout=30) as response:
            final_url = response.geturl()
            _validate_remote_url(final_url)
            content_length = response.headers.get("content-length")
            if content_length and int(content_length) > max_bytes:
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
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise RemoteImportError(
                            f"Remote dataset exceeds the {max_bytes} byte upload limit"
                        )
                    temporary.write(chunk)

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
