from __future__ import annotations

import hashlib

from openjarvis.connectors import oauth
from openjarvis.core.paths import tenant_context


def test_connector_oauth_paths_are_tenant_scoped(tmp_path, monkeypatch):
    base = tmp_path / "jarvis"
    monkeypatch.setenv("OPENJARVIS_HOME", str(base))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)

    expected = (
        base / "users" / hashlib.sha256(b"google-sub-1").hexdigest() / "connectors"
    )
    with tenant_context("google-sub-1"):
        assert oauth._connectors_dir() == expected
        assert oauth._shared_google_credentials_path() == str(expected / "google.json")


def test_connector_oauth_keeps_legacy_path_without_tenant(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy-connectors"
    monkeypatch.setattr(oauth, "_CONNECTORS_DIR", legacy)

    assert oauth._connectors_dir() == legacy
    assert oauth._shared_google_credentials_path() == str(legacy / "google.json")
