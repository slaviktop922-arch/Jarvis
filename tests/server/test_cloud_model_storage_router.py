"""Tests for private cloud model storage validation and setup guards."""

from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from openjarvis.server import cloud_model_storage_router as storage


def test_validates_hugging_face_model_and_relative_gguf_path():
    assert storage._validated_model_file(
        "Qwen/Qwen3-GGUF", "Q4_K_M/model.gguf"
    ) == ("Qwen/Qwen3-GGUF", "Q4_K_M/model.gguf")


@pytest.mark.parametrize(
    ("model_id", "file_name"),
    [
        ("bad model/repo", "model.gguf"),
        ("owner/repo", "../model.gguf"),
        ("owner/repo", "/model.gguf"),
        ("owner/repo", "weights/model.bin"),
        ("owner/repo", "weights\\\\..\\\\model.gguf"),
    ],
)
def test_rejects_unsafe_or_non_gguf_model_paths(model_id, file_name):
    with pytest.raises(HTTPException) as error:
        storage._validated_model_file(model_id, file_name)
    assert error.value.status_code == 400



def test_tus_endpoint_uses_direct_storage_hostname():
    assert storage._tus_upload_endpoint(
        "https://exampleproject.supabase.co"
    ) == (
        "https://exampleproject.storage.supabase.co"
        "/storage/v1/upload/resumable"
    )


def test_tus_metadata_encodes_private_object_fields():
    metadata = storage._tus_metadata(
        "private-model-library", "account/model.gguf"
    )
    decoded = {
        key: base64.b64decode(value).decode("utf-8")
        for item in metadata.split(",")
        for key, value in [item.split(" ", 1)]
    }
    assert decoded == {
        "bucketName": "private-model-library",
        "objectName": "account/model.gguf",
        "contentType": "application/octet-stream",
        "cacheControl": "3600",
    }


def test_cloud_storage_requires_server_only_supabase_secret(monkeypatch):
    for name in (
        "OPENJARVIS_SUPABASE_URL",
        "SUPABASE_URL",
        "OPENJARVIS_SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(HTTPException) as error:
        storage._config()

    assert error.value.status_code == 503
    assert "SUPABASE_SERVICE_ROLE_KEY" in error.value.detail


def test_cloud_storage_requires_an_authenticated_account(monkeypatch):
    monkeypatch.setattr(storage, "get_tenant_subject", lambda: None)
    request = SimpleNamespace(state=SimpleNamespace(user_id=None))

    with pytest.raises(HTTPException) as error:
        storage._subject(request)

    assert error.value.status_code == 401
