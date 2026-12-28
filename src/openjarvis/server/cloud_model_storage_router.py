"""Private per-account cloud storage for downloadable GGUF models.

The storage provider credentials are server-only. File ownership is always
derived from the authenticated Google session; clients cannot submit an owner.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from openjarvis.core.paths import get_tenant_subject

QUOTA_BYTES = 5 * 1024 * 1024 * 1024
_BUCKET_DEFAULT = "private-model-library"
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_FILE_PART_RE = re.compile(r"^[A-Za-z0-9_.+-]+$")


class ModelDownloadRequest(BaseModel):
    model_id: str = Field(min_length=3, max_length=200)
    file_name: str = Field(min_length=1, max_length=240)


def _config() -> tuple[str, str, str]:
    base_url = (
        os.environ.get("OPENJARVIS_SUPABASE_URL")
        or os.environ.get("SUPABASE_URL")
        or ""
    ).strip().rstrip("/")
    service_key = (
        os.environ.get("OPENJARVIS_SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or ""
    ).strip()
    bucket = os.environ.get("OPENJARVIS_CLOUD_MODEL_BUCKET", _BUCKET_DEFAULT).strip()
    if not base_url or not service_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "Private cloud storage is not configured. Set "
                "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY on the server, "
                "then apply the cloud model storage migration."
            ),
        )
    if not base_url.startswith("https://") or not re.fullmatch(
        r"[A-Za-z0-9_-]{3,100}", bucket
    ):
        raise HTTPException(
            status_code=503,
            detail="Cloud storage configuration is invalid.",
        )
    return base_url, service_key, bucket


def _headers(service_key: str) -> dict[str, str]:
    return {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Accept": "application/json",
    }


def _subject(request: Request) -> str:
    subject = get_tenant_subject() or getattr(request.state, "user_id", None)
    if not subject:
        raise HTTPException(
            status_code=401,
            detail="Sign in with your account to use private cloud storage.",
        )
    return str(subject)


def _validated_model_file(model_id: str, file_name: str) -> tuple[str, str]:
    model_id = model_id.strip()
    file_name = file_name.strip().replace("\\", "/")
    if not _MODEL_ID_RE.fullmatch(model_id):
        raise HTTPException(status_code=400, detail="Invalid Hugging Face model ID.")
    path = PurePosixPath(file_name)
    if (
        path.is_absolute()
        or not path.parts
        or any(
            part in {"", ".", ".."} or not _FILE_PART_RE.fullmatch(part)
            for part in path.parts
        )
        or path.suffix.lower() != ".gguf"
    ):
        raise HTTPException(
            status_code=400,
            detail="Only safe relative GGUF file paths are supported.",
        )
    return model_id, path.as_posix()


def _provider_error(response: httpx.Response, operation: str) -> HTTPException:
    body = response.text[:500].lower()
    if "quota_exceeded" in body or "cloud_storage_quota_exceeded" in body:
        return HTTPException(
            status_code=413,
            detail="The 5 GB cloud storage quota would be exceeded.",
        )
    if "already_exists" in body or response.status_code == 409:
        return HTTPException(
            status_code=409,
            detail="This model file is already stored in your cloud.",
        )
    if response.status_code in {401, 403}:
        return HTTPException(
            status_code=503,
            detail=(
                "Cloud storage credentials or bucket permissions are not configured "
                "correctly."
            ),
        )
    return HTTPException(
        status_code=502,
        detail=(
            f"Cloud storage provider failed during {operation} "
            f"(HTTP {response.status_code})."
        ),
    )


async def _rest_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, str] | None = None,
    json: dict[str, Any] | None = None,
) -> httpx.Response:
    response = await client.request(
        method,
        url,
        headers=headers,
        params=params,
        json=json,
    )
    if not response.is_success:
        raise _provider_error(response, method.lower())
    return response


async def _list_rows(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    subject: str,
) -> list[dict[str, Any]]:
    response = await _rest_request(
        client,
        "GET",
        f"{base_url}/rest/v1/cloud_model_files",
        headers=headers,
        params={
            "owner_id": f"eq.{subject}",
            "select": "id,model_id,file_name,size_bytes,sha256,status,created_at",
            "order": "created_at.desc",
        },
    )
    rows = response.json()
    if not isinstance(rows, list):
        raise HTTPException(
            status_code=502,
            detail="Cloud storage returned invalid file metadata.",
        )
    return [row for row in rows if isinstance(row, dict)]


def create_cloud_model_storage_router() -> APIRouter:
    cloud_router = APIRouter(prefix="/api/cloud-storage", tags=["cloud-storage"])
    @cloud_router.get("/quota")
    async def quota(request: Request) -> dict[str, Any]:
        subject = _subject(request)
        base_url, service_key, _ = _config()
        timeout = httpx.Timeout(20.0, connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            rows = await _list_rows(client, base_url, _headers(service_key), subject)
        used = sum(
            max(0, int(row.get("size_bytes") or 0))
            for row in rows
            if row.get("status") in {"pending", "ready"}
        )
        return {
            "limit_bytes": QUOTA_BYTES,
            "used_bytes": used,
            "available_bytes": max(0, QUOTA_BYTES - used),
            "files": rows,
            "storage": "private",
        }

    @cloud_router.post("/models/download")
    async def download_model(
        body: ModelDownloadRequest, request: Request
    ) -> dict[str, Any]:
        subject = _subject(request)
        model_id, file_name = _validated_model_file(body.model_id, body.file_name)
        base_url, service_key, bucket = _config()
        admin_headers = _headers(service_key)
        timeout = httpx.Timeout(
            1800.0,
            connect=20.0,
            read=1800.0,
            write=1800.0,
            pool=20.0,
        )

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            # Verify the model is publicly readable and obtain the exact file size
            # from Hugging Face metadata; never accept a client-supplied URL or size.
            safe_model = "/".join(quote(part, safe="") for part in model_id.split("/"))
            metadata_response = await client.get(
                f"https://huggingface.co/api/models/{safe_model}?blobs=true",
                headers={"Accept": "application/json"},
            )
            if metadata_response.status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail="Hugging Face model was not found or is private.",
                )
            if not metadata_response.is_success:
                raise HTTPException(
                    status_code=502,
                    detail="Could not verify Hugging Face model metadata.",
                )
            metadata = metadata_response.json()
            if (
                not isinstance(metadata, dict)
                or metadata.get("gated") not in (None, False, "false")
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Gated models cannot be copied to cloud storage.",
                )
            siblings = metadata.get("siblings")
            if not isinstance(siblings, list):
                raise HTTPException(
                    status_code=502,
                    detail="Hugging Face returned invalid model metadata.",
                )
            selected = next(
                (
                    item for item in siblings
                    if isinstance(item, dict) and item.get("rfilename") == file_name
                ),
                None,
            )
            if selected is None:
                raise HTTPException(
                    status_code=404,
                    detail="The selected GGUF file does not exist in this model.",
                )
            lfs = selected.get("lfs") if isinstance(selected.get("lfs"), dict) else {}
            size = lfs.get("size") if isinstance(lfs, dict) else None
            if not isinstance(size, int):
                size = selected.get("size")
            if not isinstance(size, int) or size <= 0:
                raise HTTPException(
                    status_code=422,
                    detail="Hugging Face did not provide a reliable file size.",
                )
            if size > QUOTA_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="This file is larger than the entire 5 GB cloud quota.",
                )
            digest = lfs.get("oid") if isinstance(lfs, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(
                r"[a-fA-F0-9]{64}", digest
            ):
                digest = None

            existing = [
                row
                for row in await _list_rows(
                    client, base_url, admin_headers, subject
                )
                if row.get("model_id") == model_id
                and row.get("file_name") == file_name
                and row.get("status") in {"pending", "ready"}
            ]
            if existing:
                raise HTTPException(
                    status_code=409,
                    detail="This model file is already stored in your cloud.",
                )

            owner_hash = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]
            object_path = f"{owner_hash}/{uuid.uuid4().hex}/{file_name}"
            reserve_response = await _rest_request(
                client,
                "POST",
                f"{base_url}/rest/v1/rpc/reserve_cloud_model_file",
                headers=admin_headers,
                json={
                    "p_owner_id": subject,
                    "p_model_id": model_id,
                    "p_file_name": file_name,
                    "p_object_path": object_path,
                    "p_size_bytes": size,
                    "p_sha256": digest,
                },
            )
            reservation = reserve_response.json()
            reservation_id = str(reservation).strip('"')
            try:
                safe_file = "/".join(
                    quote(part, safe="") for part in file_name.split("/")
                )
                download_url = (
                    f"https://huggingface.co/{safe_model}/resolve/main/{safe_file}"
                )
                storage_url = (
                    f"{base_url}/storage/v1/object/"
                    f"{quote(bucket, safe='')}/{quote(object_path, safe='/')}"
                )
                async with client.stream(
                    "GET",
                    download_url,
                    headers={
                        "Accept": "application/octet-stream",
                        "Accept-Encoding": "identity",
                    },
                ) as upstream:
                    if not upstream.is_success:
                        raise HTTPException(
                            status_code=502,
                            detail=(
                                "Hugging Face file download failed "
                                f"(HTTP {upstream.status_code})."
                            ),
                        )
                    upstream_size = upstream.headers.get("content-length")
                    if (
                        upstream_size
                        and upstream_size.isdigit()
                        and int(upstream_size) != size
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                "Model file size changed after metadata verification."
                            ),
                        )

                    sent = 0

                    async def chunks():
                        nonlocal sent
                        async for chunk in upstream.aiter_bytes(1024 * 1024):
                            sent += len(chunk)
                            if sent > size:
                                raise RuntimeError(
                                    "Downloaded model exceeded its verified size."
                                )
                            yield chunk

                    upload_headers = {
                        **admin_headers,
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(size),
                        "x-upsert": "false",
                    }
                    uploaded = await client.post(
                        storage_url,
                        headers=upload_headers,
                        content=chunks(),
                    )
                    if not uploaded.is_success:
                        raise _provider_error(uploaded, "model upload")
                    if sent != size:
                        raise RuntimeError(
                            "Downloaded model did not match its verified size."
                        )

                await _rest_request(
                    client,
                    "PATCH",
                    f"{base_url}/rest/v1/cloud_model_files",
                    headers={**admin_headers, "Prefer": "return=minimal"},
                    params={
                        "id": f"eq.{reservation_id}",
                        "owner_id": f"eq.{subject}",
                    },
                    json={"status": "ready"},
                )
            except Exception:
                # A failed transfer must release the reserved quota and remove
                # any partially uploaded private object.
                try:
                    await client.delete(storage_url, headers=admin_headers)
                except Exception:
                    pass
                try:
                    await client.delete(
                        f"{base_url}/rest/v1/cloud_model_files",
                        headers=admin_headers,
                        params={
                            "id": f"eq.{reservation_id}",
                            "owner_id": f"eq.{subject}",
                        },
                    )
                except Exception:
                    pass
                raise

            return {
                "status": "ready",
                "file": {
                    "id": reservation_id,
                    "model_id": model_id,
                    "file_name": file_name,
                    "size_bytes": size,
                    "sha256": digest,
                },
            }

    @cloud_router.delete("/models/{file_id}")
    async def delete_model(file_id: str, request: Request) -> dict[str, Any]:
        subject = _subject(request)
        try:
            normalized_id = str(uuid.UUID(file_id))
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid cloud model file ID.",
            ) from exc
        base_url, service_key, bucket = _config()
        admin_headers = _headers(service_key)
        timeout = httpx.Timeout(30.0, connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await _rest_request(
                client,
                "GET",
                f"{base_url}/rest/v1/cloud_model_files",
                headers=admin_headers,
                params={
                    "id": f"eq.{normalized_id}",
                    "owner_id": f"eq.{subject}",
                    "select": "id,object_path,size_bytes",
                    "limit": "1",
                },
            )
            rows = response.json()
            if not isinstance(rows, list) or not rows:
                raise HTTPException(
                    status_code=404,
                    detail="Cloud model file was not found.",
                )
            row = rows[0]
            object_path = str(row.get("object_path") or "")
            if not object_path:
                raise HTTPException(
                    status_code=502,
                    detail="Cloud model metadata is incomplete.",
                )
            storage_url = (
                f"{base_url}/storage/v1/object/"
                f"{quote(bucket, safe='')}/{quote(object_path, safe='/')}"
            )
            deleted = await client.delete(storage_url, headers=admin_headers)
            if not deleted.is_success and deleted.status_code != 404:
                raise _provider_error(deleted, "model deletion")
            await _rest_request(
                client,
                "DELETE",
                f"{base_url}/rest/v1/cloud_model_files",
                headers=admin_headers,
                params={"id": f"eq.{normalized_id}", "owner_id": f"eq.{subject}"},
            )
        return {
            "status": "deleted",
            "id": normalized_id,
            "freed_bytes": int(row.get("size_bytes") or 0),
        }

    return cloud_router
