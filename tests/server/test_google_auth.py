from __future__ import annotations

import hashlib
from types import SimpleNamespace

import httpx
import respx
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from openjarvis.core.paths import get_config_dir, get_tenant_subject
from openjarvis.server import google_auth_router
from openjarvis.server.auth_middleware import AuthMiddleware, authenticate_websocket
from openjarvis.server.auth_sessions import issue_session, verify_session
from openjarvis.server.sync_router import create_sync_router
from openjarvis.server.tenant_middleware import TenantContextMiddleware

_API_KEY = "test-openjarvis-key"


def _enable_google_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("JARVIS_MULTIUSER_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI",
        "https://jarvis.example/api/auth/google/callback",
    )
    app = FastAPI()
    app.include_router(google_auth_router.create_google_auth_router(_API_KEY))
    app.include_router(create_sync_router())
    app.add_middleware(AuthMiddleware, api_key=_API_KEY)
    app.add_middleware(TenantContextMiddleware, api_key=_API_KEY)
    app.state.config = SimpleNamespace(
        telemetry=SimpleNamespace(db_path=str(tmp_path / "shared" / "telemetry.db"))
    )

    @app.get("/api/private")
    async def private(request: Request):
        from openjarvis.server.api_routes import _telemetry_db_path
        from openjarvis.server.upload_router import _get_store

        knowledge_store = _get_store()
        try:
            knowledge_db = knowledge_store._db_path
        finally:
            knowledge_store.close()
        return {
            "user_id": request.state.user_id,
            "data_dir": str(get_config_dir()),
            "telemetry_db": str(_telemetry_db_path(request)),
            "knowledge_db": knowledge_db,
        }

    @app.websocket("/api/private/ws")
    async def private_ws(websocket: WebSocket):
        authorized, protocol = authenticate_websocket(websocket, _API_KEY)
        if not authorized:
            await websocket.close(code=1008)
            return
        await websocket.accept(subprotocol=protocol)
        await websocket.send_json(
            {
                "user_id": websocket.scope.get("state", {}).get("user_id"),
                "tenant_subject": get_tenant_subject(),
                "data_dir": str(get_config_dir()),
            }
        )

    @app.get("/api/private/stream")
    async def private_stream():
        async def body():
            yield get_tenant_subject() or "no-tenant"

        return StreamingResponse(body())

    @app.get("/v1/managed-agents")
    async def managed_agents():
        if get_tenant_subject() is None:
            return {"agents": None}
        return {"agents": []}

    return TestClient(app, follow_redirects=False)


def test_google_auth_is_disabled_until_multiuser_flag(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)
    monkeypatch.setenv("JARVIS_MULTIUSER_ENABLED", "false")

    response = client.get("/api/auth/session")

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "authenticated": False,
        "email": None,
        "subject": None,
    }
    assert client.get("/api/auth/google/start").status_code == 404


def test_auth_session_is_never_cached(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)

    response = client.get("/api/auth/session")

    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["vary"] == "Cookie"


def test_cross_device_sync_requires_google_session(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)

    response = client.get("/api/sync/state")

    assert response.status_code == 401
    assert response.json()["detail"] == "Google sign-in required"


def test_cross_device_sync_round_trips_account_state(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)
    session = issue_session("google-user-sync", "sync@example.com", _API_KEY)
    client.cookies.set("openjarvis_session", session)

    put = client.put(
        "/api/sync/state",
        json={
            "version": 1,
            "settings": {"theme": "dark", "fontSize": "large"},
            "conversations": {
                "chat-1": {"id": "chat-1", "title": "Synced chat", "messages": []}
            },
            "activeId": "chat-1",
            "updatedAt": "2026-12-22T06:30:00Z",
        },
    )

    assert put.status_code == 200
    assert put.json()["revision"] == 1
    assert put.headers["cache-control"] == "no-store"

    get = client.get("/api/sync/state")
    assert get.status_code == 200
    assert get.json()["state"]["settings"]["theme"] == "dark"
    assert get.json()["state"]["activeId"] == "chat-1"


def test_google_auth_allows_api_key_without_account_session(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)

    response = client.get(
        "/api/private",
        headers={"Authorization": f"Bearer {_API_KEY}"},
    )

    assert response.status_code == 200
    assert response.json()["user_id"] is None


def test_managed_agent_routes_require_google_session(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)

    unauthenticated = client.get(
        "/v1/managed-agents",
        headers={"Authorization": f"Bearer {_API_KEY}"},
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["detail"] == "Google sign-in required"

    session = issue_session("google-user-agents", "agents@example.com", _API_KEY)
    client.cookies.set("openjarvis_session", session)
    authenticated = client.get("/v1/managed-agents")
    assert authenticated.status_code == 200


def test_google_auth_allows_api_key_only_websocket(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)
    with client.websocket_connect(
        "/api/private/ws",
        headers={"Authorization": f"Bearer {_API_KEY}"},
    ) as websocket:
        payload = websocket.receive_json()
    assert payload["user_id"] is None


def test_google_oauth_sets_account_session_and_tenant_context(
    monkeypatch,
    tmp_path,
):
    client = _enable_google_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(
        google_auth_router,
        "_verify_google_id_token",
        lambda token, client_id: {
            "sub": "google-user-123",
            "email": "User@Example.com",
            "email_verified": True,
            "iss": "https://accounts.google.com",
        },
    )
    with respx.mock(assert_all_called=True) as routes:
        routes.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"id_token": "verified-token"})
        )

        start = client.get("/api/auth/google/start")
        assert start.status_code == 302
        assert "accounts.google.com" in start.headers["location"]
        state = client.cookies.get("openjarvis_google_oauth_state")
        assert state

        callback = client.get(
            "/api/auth/google/callback",
            params={"code": "auth-code", "state": state},
        )

    assert callback.status_code == 303
    session = client.get("/api/auth/session")
    assert session.json() == {
        "enabled": True,
        "authenticated": True,
        "email": "user@example.com",
        "subject": "google-user-123",
    }

    private = client.get("/api/private")
    assert private.status_code == 200
    assert private.json()["user_id"] == "google-user-123"
    expected_data_dir = (
        tmp_path / "jarvis" / "users" / hashlib.sha256(b"google-user-123").hexdigest()
    )
    assert private.json()["data_dir"] == str(expected_data_dir)
    assert "google-user-123" not in private.json()["data_dir"]
    assert private.json()["telemetry_db"] == str(expected_data_dir / "telemetry.db")
    assert private.json()["knowledge_db"] == str(expected_data_dir / "knowledge.db")
    streamed_subject = client.get("/api/private/stream")
    assert streamed_subject.text == "google-user-123"
    with client.websocket_connect("/api/private/ws") as websocket:
        socket_identity = websocket.receive_json()
    assert socket_identity == {
        "user_id": "google-user-123",
        "tenant_subject": "google-user-123",
        "data_dir": str(expected_data_dir),
    }


def test_android_google_oauth_returns_one_time_session_handoff(
    monkeypatch,
    tmp_path,
):
    client = _enable_google_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(
        google_auth_router,
        "_verify_google_id_token",
        lambda token, client_id: {
            "sub": "google-user-android",
            "email": "android@example.com",
            "email_verified": True,
            "iss": "https://accounts.google.com",
        },
    )
    with respx.mock(assert_all_called=True) as routes:
        routes.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"id_token": "verified-token"})
        )
        start = client.get("/api/auth/google/start", params={"client": "android"})
        assert start.status_code == 302
        state = client.cookies.get("openjarvis_google_oauth_state")
        callback = client.get(
            "/api/auth/google/callback",
            params={"code": "auth-code", "state": state},
        )

    assert callback.status_code == 303
    assert callback.headers["location"].startswith("jarviz://auth?code=")
    handoff_code = callback.headers["location"].split("code=", 1)[1]
    rejected = client.post(
        "/api/auth/google/mobile-exchange",
        headers={"Origin": "https://untrusted.example"},
        json={"code": handoff_code},
    )
    assert rejected.status_code == 403

    exchange = client.post(
        "/api/auth/google/mobile-exchange",
        headers={"Origin": "https://appassets.androidplatform.net"},
        json={"code": handoff_code},
    )
    assert exchange.status_code == 200
    assert "samesite=none" in exchange.headers["set-cookie"].lower()
    assert client.get("/api/auth/session").json()["subject"] == "google-user-android"
    replay = client.post(
        "/api/auth/google/mobile-exchange",
        headers={"Origin": "https://appassets.androidplatform.net"},
        json={"code": handoff_code},
    )
    assert replay.status_code == 401


def test_google_callback_rejects_mismatched_oauth_state(monkeypatch, tmp_path):
    client = _enable_google_auth(monkeypatch, tmp_path)
    client.get("/api/auth/google/start")

    response = client.get(
        "/api/auth/google/callback",
        params={"code": "auth-code", "state": "forged-state"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid Google sign-in state"


def test_signed_sessions_expire_and_bind_to_api_key():
    token = issue_session(
        "google-user-123",
        "user@example.com",
        _API_KEY,
        now=100,
    )

    assert verify_session(token, _API_KEY, now=101) == {
        "sub": "google-user-123",
        "email": "user@example.com",
    }
    assert verify_session(token, _API_KEY, now=100 + 12 * 60 * 60) is None
    assert verify_session(token, "different-key", now=101) is None
    assert verify_session(f"{token}x", _API_KEY, now=101) is None
