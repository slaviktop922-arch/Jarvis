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
    monkeypatch.setattr(github, "_pending_requests", {})
    monkeypatch.setattr(github, "_once_grants", {})
    monkeypatch.setattr(github, "_temporary_denials", {})
    monkeypatch.setattr(github, "_token", lambda: "test-token")
    monkeypatch.setattr(
        github,
        "_config",
        lambda: {
            "repositories": list(state["repositories"]),
            "permissions": dict(state["permissions"]),
        },
    )
    monkeypatch.setattr(
        github,
        "_save",
        lambda data: state.update(
            {
                "repositories": list(data["repositories"]),
                "permissions": dict(data["permissions"]),
            }
        ),
    )
    monkeypatch.setattr(
        github,
        "_github",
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
    response = client.post(
        "/v1/plugins/github/authorize",
        json={"repository": "octocat/other", "scope": "read", "decision": "once"},
    )
    assert response.status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_one_time_grant_can_only_be_consumed_once(github_client):
    client, _ = github_client
    response = client.post(
        "/v1/plugins/github/authorize",
        json={"repository": "octocat/demo", "scope": "read", "decision": "once"},
    )
    assert response.status_code == 200
    grant_id = response.json()["grant_id"]
    consumed = client.post(f"/v1/plugins/github/authorize/consume/{grant_id}")
    assert consumed.status_code == 200
    reused = client.post(f"/v1/plugins/github/authorize/consume/{grant_id}")
    assert reused.status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_always_permission_is_scoped_to_repository_and_action(github_client):
    client, state = github_client
    response = client.put(
        "/v1/plugins/github/permissions/octocat/demo",
        json={"scope": "write", "decision": "always"},
    )
    assert response.status_code == 200
    assert state["permissions"] == {"octocat/demo:write": "always"}
    allowed = client.post(
        "/v1/plugins/github/authorize",
        json={"repository": "octocat/demo", "scope": "write", "decision": "once"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["remembered"] is True
    blocked = client.post(
        "/v1/plugins/github/authorize",
        json={"repository": "octocat/demo", "scope": "actions", "decision": "once"},
    )
    assert blocked.status_code == 200
    assert blocked.json()["remembered"] is False


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_deny_rule_blocks_future_requests(github_client):
    client, _ = github_client
    assert (
        client.put(
            "/v1/plugins/github/permissions/octocat/demo",
            json={"scope": "read", "decision": "deny"},
        ).status_code
        == 200
    )
    response = client.post(
        "/v1/plugins/github/authorize",
        json={"repository": "octocat/demo", "scope": "read", "decision": "once"},
    )
    assert response.status_code == 403


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_request_once_grant_is_consumed_by_next_tool_call(
    github_client,
):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, _ = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "read")
    requests = client.get("/v1/plugins/github/requests/pending").json()["requests"]
    assert len(requests) == 1
    request_id = requests[0]["id"]
    approved = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "once"},
    )
    assert approved.status_code == 200
    assert authorize_repository_action("octocat/demo", "read") == "octocat/demo"
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "read")


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_always_allow_is_remembered(github_client):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, state = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "write")
    request_id = client.get("/v1/plugins/github/requests/pending").json()["requests"][
        0
    ]["id"]
    response = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "always"},
    )
    assert response.status_code == 200
    assert state["permissions"]["octocat/demo:write"] == "always"
    assert authorize_repository_action("octocat/demo", "write") == "octocat/demo"


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_deny_blocks_the_pending_scope(github_client):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, _ = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "actions")
    request_id = client.get("/v1/plugins/github/requests/pending").json()["requests"][
        0
    ]["id"]
    response = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "deny"},
++ tests/server/test_github_repository_tools.py
"""Tests for GitHub repository tools and branch safety."""

from __future__ import annotations

from openjarvis.tools.github_repository import (

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    HAS_FASTAPI = True
except ImportError:
    from openjarvis.tools import github_repository as tools

    calls = []

    def authorize(repo, scope, grant=""):
        calls.append((repo, scope))
        return repo

    monkeypatch.setattr(tools, "_authorize", authorize)
    monkeypatch.setattr(
        tools,
        "_call_github",
        lambda method, path, **kwargs: {
            "encoding": "base64",
            "content": "SGVsbG8=",
            "sha": "blob-sha",
        },
    )
    result = GitHubRepositoryReadFileTool().execute(
        repository="octocat/demo", path="README.md"
    )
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


    from openjarvis.tools import github_repository as tools

    calls = []

    def authorize(repo, scope, grant=""):
        calls.append((repo, scope))
        return repo

    monkeypatch.setattr(tools, "_authorize", authorize)
    monkeypatch.setattr(
        tools,
        "_call_github",
        lambda method, path, **kwargs: {"commit": {"sha": "commit-sha"}},
    )
    from openjarvis.tools.github_repository import GitHubRepositoryUpdateFileTool

    result = GitHubRepositoryUpdateFileTool().execute(
++ tests/tools/test_tool_runner_context.py
"""Background tool workers must retain request-scoped context variables."""

from __future__ import annotations

from contextvars import ContextVar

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
    monkeypatch.setattr(github, "_pending_requests", {})
    monkeypatch.setattr(github, "_once_grants", {})
    monkeypatch.setattr(github, "_temporary_denials", {})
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
    consumed = client.post(f"/v1/plugins/github/authorize/consume/{grant_id}")
    assert consumed.status_code == 200
    reused = client.post(f"/v1/plugins/github/authorize/consume/{grant_id}")
    assert reused.status_code == 403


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


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_request_once_grant_is_consumed_by_next_tool_call(
    github_client,
):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, _ = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "read")
    requests = client.get("/v1/plugins/github/requests/pending").json()["requests"]
    assert len(requests) == 1
    request_id = requests[0]["id"]
    approved = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "once"},
    )
    assert approved.status_code == 200
    assert authorize_repository_action("octocat/demo", "read") == "octocat/demo"
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "read")


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_always_allow_is_remembered(github_client):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, state = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "write")
    request_id = client.get("/v1/plugins/github/requests/pending").json()[
        "requests"
    ][0]["id"]
    response = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "always"},
    )
    assert response.status_code == 200
    assert state["permissions"]["octocat/demo:write"] == "always"
    assert authorize_repository_action("octocat/demo", "write") == "octocat/demo"


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_chat_permission_deny_blocks_the_pending_scope(github_client):
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, _ = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "actions")
    request_id = client.get("/v1/plugins/github/requests/pending").json()[
        "requests"
    ][0]["id"]
    response = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "deny"},
    )
    assert response.status_code == 200
    with pytest.raises(PermissionError, match="denied"):
        authorize_repository_action("octocat/demo", "actions")


@pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")
def test_github_approval_requests_and_grants_are_tenant_isolated(github_client):
    from openjarvis.core.paths import tenant_context
    from openjarvis.server.github_repository_router import authorize_repository_action

    client, _ = github_client
    with tenant_context("account-a"):
        with pytest.raises(PermissionError, match="approval card"):
            authorize_repository_action("octocat/demo", "read")
        request_a = client.get("/v1/plugins/github/requests/pending").json()[
            "requests"
        ][0]["id"]

    with tenant_context("account-b"):
        pending = client.get("/v1/plugins/github/requests/pending").json()
        assert pending["requests"] == []
        denied_cross_account = client.post(
            f"/v1/plugins/github/requests/{request_a}/decision",
            json={"decision": "once"},
        )
        assert denied_cross_account.status_code == 404
        with pytest.raises(PermissionError, match="approval card"):
            authorize_repository_action("octocat/demo", "read")
        request_b = client.get("/v1/plugins/github/requests/pending").json()[
            "requests"
        ][0]["id"]

    with tenant_context("account-a"):
        approved = client.post(
            f"/v1/plugins/github/requests/{request_a}/decision",
            json={"decision": "once"},
        )
        assert approved.status_code == 200
        assert authorize_repository_action("octocat/demo", "read") == "octocat/demo"

    with tenant_context("account-b"):
        pending = client.get("/v1/plugins/github/requests/pending").json()
        assert pending["requests"][0]["id"] == request_b
        with pytest.raises(PermissionError, match="approval card"):
            authorize_repository_action("octocat/demo", "read")
