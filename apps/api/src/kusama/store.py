from __future__ import annotations

import os
import re
import shutil
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from uuid import UUID, uuid4

from postgrest.exceptions import APIError
from supabase import Client, create_client

from kusama.datasets import DatasetProfile

BUCKET = "datasets"


class DatasetNotFoundError(Exception):
    pass


@lru_cache(maxsize=1)
def get_client() -> Client:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured"
        )
    return create_client(url, key)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "dataset"


def get_or_create_project(user_id: str) -> str:
    client = get_client()
    response = (
        client.table("projects")
        .select("id")
        .eq("owner_id", user_id)
        .limit(1)
        .execute()
    )
    if response.data:
        return response.data[0]["id"]

    try:
        created = (
            client.table("projects")
            .insert({"name": "Personal workspace", "owner_id": user_id})
            .execute()
        )
        return created.data[0]["id"]
    except APIError as error:
        if error.code != "23505":
            raise
        response = (
            client.table("projects")
            .select("id")
            .eq("owner_id", user_id)
            .limit(1)
            .execute()
        )
        if response.data:
            return response.data[0]["id"]
        raise


def persist_dataset(
    name: str,
    source_filename: str,
    source: Path,
    normalized: Path,
    profile: DatasetProfile,
    user_id: str,
) -> str:
    client = get_client()
    project_id = get_or_create_project(user_id)
    dataset_id = uuid4()
    version_id = uuid4()
    extension = source.suffix.lower()
    prefix = f"{user_id}/{dataset_id}/{version_id}"
    source_path = f"{prefix}/original{extension}"
    normalized_path = f"{prefix}/normalized.parquet"
    uploaded: list[str] = []

    try:
        client.storage.from_(BUCKET).upload(
            source_path,
            source,
            {
                "content-type": (
                    "text/csv"
                    if extension == ".csv"
                    else "application/vnd.apache.parquet"
                )
            },
        )
        uploaded.append(source_path)
        client.storage.from_(BUCKET).upload(
            normalized_path,
            normalized,
            {"content-type": "application/vnd.apache.parquet"},
        )
        uploaded.append(normalized_path)

        client.table("datasets").insert(
            {
                "id": str(dataset_id),
                "project_id": project_id,
                "name": name,
                "slug": f"{_slugify(name)}-{str(dataset_id)[:8]}",
            }
        ).execute()
        client.table("dataset_versions").insert(
            {
                "id": str(version_id),
                "dataset_id": str(dataset_id),
                "version_number": 1,
                "status": "ready",
                "source_filename": source_filename,
                "source_format": extension.removeprefix("."),
                "source_path": source_path,
                "normalized_path": normalized_path,
                "row_count": profile.row_count,
                "column_count": profile.column_count,
                "size_bytes": profile.size_bytes,
                "completeness": profile.completeness,
                "duplicate_percentage": profile.duplicate_percentage,
                "preview": profile.preview,
            }
        ).execute()
        if profile.columns:
            client.table("dataset_columns").insert(
                [
                    {
                        "dataset_version_id": str(version_id),
                        "position": position,
                        "name": column.name,
                        "data_type": column.type,
                        "null_percentage": column.null_percentage,
                        "unique_count": column.unique_count,
                        "sample": column.sample,
                    }
                    for position, column in enumerate(profile.columns)
                ]
            ).execute()
        return str(version_id)
    except Exception:
        try:
            if uploaded:
                client.storage.from_(BUCKET).remove(uploaded)
        finally:
            client.table("datasets").delete().eq("id", str(dataset_id)).execute()
        raise


def get_dataset(version_id: str, user_id: str) -> dict:
    UUID(version_id)
    response = (
        get_client()
        .table("dataset_versions")
        .select(
            "*,datasets!inner(name,slug,projects!inner(owner_id)),dataset_columns(*)"
        )
        .eq("id", version_id)
        .maybe_single()
        .execute()
    )
    if response.data is None:
        raise DatasetNotFoundError("Dataset version not found")

    dataset = response.data
    if dataset["datasets"]["projects"]["owner_id"] != user_id:
        raise DatasetNotFoundError("Dataset version not found")
    dataset["datasets"].pop("projects")
    return dataset


def download_normalized(version_id: str, user_id: str) -> NamedTemporaryFile:
    dataset = get_dataset(version_id, user_id)
    temporary = NamedTemporaryFile(suffix=".parquet")
    try:
        signed_url = get_client().storage.from_(BUCKET).create_signed_url(
            dataset["normalized_path"], 60
        )["signedURL"]
        if not signed_url:
            raise RuntimeError("Supabase did not return a download URL")
        with urlopen(signed_url, timeout=60) as response:
            shutil.copyfileobj(response, temporary, length=1024 * 1024)
        temporary.flush()
        return temporary
    except Exception:
        temporary.close()
        raise
