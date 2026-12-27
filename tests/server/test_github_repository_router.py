"""Tests for GitHub repository plugin allowlisting and permission decisions."""
from __future__ import annotations

import pytest

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


@pytest.fixture
def github_client(monkeypatch):
    import openjarvis.server.github_repository_router as github

    state = {"repositories": ["octocat/demo"], "permissions": {}}
    monkeypatch.setattr(github, "_token", lambda: "test-token")
    monkeypatch.setattr(github, "_config", lambda: {
        "repositories": list(state["repositories"]),
        "permissions": dict(state["permissions"]),
    })
    monkeypatch.setattr(
        github, "_save",
        lambda data: state.update({
            "repositories": list(data["repositories"]),
            "permissions": dict(data["permissions"]),
        }),
    )
    monkeypatch.setattr(
        github, "_github",
        lambda method, path, **kwargs: [
            {"full_name": "octocat/demo", "private": False, "default_branch": "main"}
        ],
    )
    app = FastAPI()
    app.include_router(github.create_github_repository_router())
    return TestClient(app), state


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_unapproved_repository_is_rejected(github_client):
    client, _ = github_client
    response = client.post("/v1/plugins/github/authorize", json={
        "repository": "octocat/other", "scope": "read", "decision": "once"
    })
    assert response.status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_one_time_grant_can_only_be_consumed_once(github_client):
    client, _ = github_client
    response = client.post("/v1/plugins/github/authorize", json={
        "repository": "octocat/demo", "scope": "read", "decision": "once"
    })
    assert response.status_code == 200
    grant_id = response.json()["grant_id"]
    assert client.post(f"/v1/plugins/github/authorize/consume/{grant_id}").status_code == 200
    assert client.post(f"/v1/plugins/github/authorize/consume/{grant_id}").status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_always_permission_is_scoped_to_repository_and_action(github_client):
    client, state = github_client
    response = client.put("/v1/plugins/github/permissions/octocat/demo", json={
        "scope": "write", "decision": "always"
    })
    assert response.status_code == 200
    assert state["permissions"] == {"octocat/demo:write": "always"}
    allowed = client.post("/v1/plugins/github/authorize", json={
        "repository": "octocat/demo", "scope": "write", "decision": "once"
    })
    assert allowed.status_code == 200
    assert allowed.json()["remembered"] is True
    blocked = client.post("/v1/plugins/github/authorize", json={
        "repository": "octocat/demo", "scope": "actions", "decision": "once"
    })
    assert blocked.status_code == 200
    assert blocked.json()["remembered"] is False


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_deny_rule_blocks_future_requests(github_client):
    client, _ = github_client
    assert client.put("/v1/plugins/github/permissions/octocat/demo", json={
        "scope": "read", "decision": "deny"
    }).status_code == 200
    response = client.post("/v1/plugins/github/authorize", json={
        "repository": "octocat/demo", "scope": "read", "decision": "once"
    })
    assert response.status_code == 403
