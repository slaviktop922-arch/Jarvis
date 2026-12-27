"""GitHub repository plugin settings and permission boundaries.

The router deliberately reuses the GitHub Notifications connector token and
keeps an explicit per-repository allowlist. It never accepts arbitrary API
hosts or repository URLs.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.paths import get_config_dir, get_tenant_subject
from openjarvis.security.file_utils import secure_write_json

_TOKEN_PATH = DEFAULT_CONFIG_DIR / "connectors" / "github.json"
_API = "https://api.github.com"
_lock = threading.RLock()
_once_grants: dict[str, dict[str, Any]] = {}
_pending_requests: dict[str, dict[str, Any]] = {}
_temporary_denials: dict[tuple[str, str, str], float] = {}


class RepositorySelection(BaseModel):
    repositories: list[str] = Field(default_factory=list, max_length=100)


class PermissionUpdate(BaseModel):
    decision: str
    scope: str = "read"


class AuthorizationRequest(BaseModel):
    repository: str
    scope: str = "read"
    decision: str


class PermissionDecision(BaseModel):
    decision: str


def _tenant_id() -> str:
    """Return the active account key for transient permission state."""
    return get_tenant_subject() or "__local__"


def _token() -> str:
    try:
        value = json.loads(_TOKEN_PATH.read_text(encoding="utf-8")).get("token", "")
    except (OSError, json.JSONDecodeError, AttributeError):
        value = ""
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(
            status_code=400,
            detail="Connect GitHub in Data Sources first.",
        )
    return value.strip()


def _config() -> dict[str, Any]:
    config_path = get_config_dir() / "plugins" / "github_repository.json"
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    repositories = data.get("repositories", [])
    permissions = data.get("permissions", {})
    if not isinstance(repositories, list):
        repositories = []
    if not isinstance(permissions, dict):
        permissions = {}
    return {
        "repositories": sorted(
            {item for item in repositories if isinstance(item, str)}
        ),
        "permissions": {
            key: value
            for key, value in permissions.items()
            if isinstance(key, str)
            and isinstance(value, str)
            and value in {"always", "deny"}
        },
    }


def _save(data: dict[str, Any]) -> None:
    config_path = get_config_dir() / "plugins" / "github_repository.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    secure_write_json(config_path, data)


def _normalize_repo(value: str) -> str:
    parts = value.strip().split("/")
    if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
        raise HTTPException(
            status_code=400,
            detail="Repository must be in owner/name format.",
        )
    return "/".join(part.lower() for part in parts)


def _github(method: str, path: str, *, token: str, **kwargs: Any) -> Any:
    if not path.startswith("/repos/") and path != "/user/repos":
        raise HTTPException(status_code=400, detail="Unsupported GitHub API path.")
    try:
        response = httpx.request(
            method,
            _API + path,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=20.0,
            **kwargs,
        )
        response.raise_for_status()
        return response.json() if response.content else {}
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(
            status_code=502,
            detail=f"GitHub API returned {status}.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach GitHub.") from exc


def _require_repo(repository: str) -> tuple[str, dict[str, Any]]:
    repo = _normalize_repo(repository)
    config = _config()
    if repo not in config["repositories"]:
        raise HTTPException(
            status_code=403,
            detail="This repository is not approved in the GitHub plugin.",
        )
    return repo, config


def authorize_repository_action(repository: str, scope: str, grant_id: str = "") -> str:
    """Enforce the active tenant's allowlist and consume a matching grant."""
    repo, config = _require_repo(repository)
    if scope not in {"read", "write", "actions"}:
        raise PermissionError("Unsupported GitHub permission scope.")
    decision = config["permissions"].get(f"{repo}:{scope}")
    if decision == "deny":
        raise PermissionError(f"GitHub {scope} access is denied for {repo}.")
    if decision == "always":
        return repo

    tenant = _tenant_id()
    now = time.time()
    with _lock:
        for key, expiry in list(_temporary_denials.items()):
            if expiry <= now:
                _temporary_denials.pop(key, None)
        for key, item in list(_once_grants.items()):
            if item.get("expires_at", 0) <= now:
                _once_grants.pop(key, None)
        for key, item in list(_pending_requests.items()):
            if item.get("expires_at", 0) <= now:
                _pending_requests.pop(key, None)

        if _temporary_denials.get((tenant, repo, scope), 0) > now:
            raise PermissionError(
                f"The user denied this GitHub {scope} request for {repo}."
            )

        if grant_id:
            candidate = _once_grants.get(grant_id)
            grant = (
                _once_grants.pop(grant_id, None)
                if candidate and candidate.get("tenant") == tenant
                else None
            )
        else:
            grant_key = next(
                (
                    key
                    for key, item in _once_grants.items()
                    if item.get("tenant") == tenant
                    and item.get("repository") == repo
                    and item.get("scope") == scope
                    and item.get("expires_at", 0) > now
                ),
                None,
            )
            grant = _once_grants.pop(grant_key, None) if grant_key else None

        if grant is not None:
            if (
                grant.get("repository") != repo
                or grant.get("scope") != scope
                or grant.get("tenant") != tenant
                or grant.get("expires_at", 0) <= now
            ):
                raise PermissionError(
                    "One-time GitHub permission is invalid, expired, or already used."
                )
            return repo

        request_id = next(
            (
                key
                for key, item in _pending_requests.items()
                if item.get("tenant") == tenant
                and item.get("repository") == repo
                and item.get("scope") == scope
                and item.get("expires_at", 0) > now
            ),
            None,
        )
        if request_id is None:
            request_id = secrets.token_urlsafe(12)
            _pending_requests[request_id] = {
                "tenant": tenant,
                "repository": repo,
                "scope": scope,
                "created_at": now,
                "expires_at": now + 300,
            }

    raise PermissionError(
        f"GitHub approval required for {scope} access to {repo}. "
        f"An approval card is waiting in chat (request {request_id})."
    )


def create_github_repository_router() -> APIRouter:
    router = APIRouter(prefix="/v1/plugins/github", tags=["plugins", "github"])

    @router.get("/status")
    def status() -> dict[str, Any]:
        connected = False
        try:
            connected = bool(_token())
        except HTTPException:
            pass
        config = _config()
        return {
            "connected": connected,
            "repositories": config["repositories"],
            "permissions": config["permissions"],
            "plugin": "github-repository",
        }

    @router.get("/available-repositories")
    def available_repositories() -> dict[str, Any]:
        token = _token()
        data = _github(
            "GET",
            "/user/repos",
            token=token,
            params={"per_page": 100, "sort": "updated"},
        )
        return {
            "repositories": [
                {
                    "full_name": item.get("full_name", ""),
                    "private": bool(item.get("private")),
                    "description": item.get("description") or "",
                    "default_branch": item.get("default_branch") or "main",
                }
                for item in data
                if isinstance(item, dict) and item.get("full_name")
            ]
        }

    @router.put("/repositories")
    def select_repositories(request: RepositorySelection) -> dict[str, Any]:
        token = _token()
        requested = sorted({_normalize_repo(item) for item in request.repositories})
        available = _github("GET", "/user/repos", token=token, params={"per_page": 100})
        accessible = {
            str(item.get("full_name", "")).lower()
            for item in available
            if isinstance(item, dict)
        }
        missing = [repo for repo in requested if repo not in accessible]
        if missing:
            raise HTTPException(
                status_code=403,
                detail=f"GitHub account cannot access: {', '.join(missing)}",
            )
        config = _config()
        removed = set(config["repositories"]) - set(requested)
        config["repositories"] = requested
        config["permissions"] = {
            key: value
            for key, value in config["permissions"].items()
            if key.split(":", 1)[0] not in removed
        }
        _save(config)
        tenant = _tenant_id()
        with _lock:
            for grant_id, grant in list(_once_grants.items()):
                if grant.get("tenant") == tenant and grant.get("repository") in removed:
                    _once_grants.pop(grant_id, None)
            for request_id, item in list(_pending_requests.items()):
                if item.get("tenant") == tenant and item.get("repository") in removed:
                    _pending_requests.pop(request_id, None)
            for key in list(_temporary_denials):
                if key[0] == tenant and key[1] in removed:
                    _temporary_denials.pop(key, None)
        return {"repositories": requested, "permissions": config["permissions"]}

    @router.delete("/repositories/{owner}/{name}")
    def remove_repository(owner: str, name: str) -> dict[str, Any]:
        repo, config = _require_repo(f"{owner}/{name}")
        config["repositories"] = [
            item for item in config["repositories"] if item != repo
        ]
        config["permissions"] = {
            key: value
            for key, value in config["permissions"].items()
            if key.split(":", 1)[0] != repo
        }
        _save(config)
        tenant = _tenant_id()
        with _lock:
            for grant_id, grant in list(_once_grants.items()):
                if grant.get("tenant") == tenant and grant.get("repository") == repo:
                    _once_grants.pop(grant_id, None)
            for request_id, item in list(_pending_requests.items()):
                if item.get("tenant") == tenant and item.get("repository") == repo:
                    _pending_requests.pop(request_id, None)
            for key in list(_temporary_denials):
                if key[0] == tenant and key[1] == repo:
                    _temporary_denials.pop(key, None)
        return {"removed": repo}

    @router.put("/permissions/{owner}/{name}")
    def set_permission(
        owner: str, name: str, request: PermissionUpdate
    ) -> dict[str, Any]:
        repo, config = _require_repo(f"{owner}/{name}")
        if request.decision not in {"ask", "always", "deny"}:
            raise HTTPException(
                status_code=400,
                detail="Decision must be ask, always, or deny.",
            )
        if request.scope not in {"read", "write", "actions"}:
            raise HTTPException(
                status_code=400,
                detail="Scope must be read, write, or actions.",
            )
        key = f"{repo}:{request.scope}"
        if request.decision == "ask":
            config["permissions"].pop(key, None)
        else:
            config["permissions"][key] = request.decision
        _save(config)
        return {
            "repository": repo,
            "scope": request.scope,
            "decision": request.decision,
        }

    @router.get("/requests/pending")
    def pending_permission_requests() -> dict[str, Any]:
        now = time.time()
        tenant = _tenant_id()
        with _lock:
            for request_id, item in list(_pending_requests.items()):
                if item.get("expires_at", 0) <= now:
                    _pending_requests.pop(request_id, None)
            requests = [
                {
                    "id": request_id,
                    "repository": item["repository"],
                    "scope": item["scope"],
                }
                for request_id, item in _pending_requests.items()
                if item.get("tenant") == tenant
            ]
        return {"requests": requests}

    @router.post("/requests/{request_id}/decision")
    def decide_permission_request(
        request_id: str, request: PermissionDecision
    ) -> dict[str, Any]:
        if request.decision not in {"once", "always", "deny"}:
            raise HTTPException(
                status_code=400,
                detail="Decision must be once, always, or deny.",
            )
        tenant = _tenant_id()
        with _lock:
            candidate = _pending_requests.get(request_id)
            pending = (
                _pending_requests.pop(request_id, None)
                if candidate and candidate.get("tenant") == tenant
                else None
            )
        if pending is None or pending.get("expires_at", 0) <= time.time():
            raise HTTPException(
                status_code=404,
                detail="Permission request expired or no longer exists.",
            )
        repo = pending["repository"]
        scope = pending["scope"]
        config = _config()
        if repo not in config["repositories"]:
            raise HTTPException(
                status_code=403,
                detail="Repository access was revoked before approval.",
            )
        if request.decision == "always":
            config["permissions"][f"{repo}:{scope}"] = "always"
            _save(config)
            return {"decision": "always", "repository": repo, "scope": scope}
        if request.decision == "once":
            grant_id = secrets.token_urlsafe(24)
            with _lock:
                _once_grants[grant_id] = {
                    "tenant": tenant,
                    "repository": repo,
                    "scope": scope,
                    "expires_at": time.time() + 300,
                }
            return {"decision": "once", "repository": repo, "scope": scope}
        with _lock:
            _temporary_denials[(tenant, repo, scope)] = time.time() + 300
        return {"decision": "deny", "repository": repo, "scope": scope}

    @router.post("/authorize")
    def authorize(request: AuthorizationRequest) -> dict[str, Any]:
        repo, config = _require_repo(request.repository)
        if request.scope not in {"read", "write", "actions"}:
            raise HTTPException(
                status_code=400,
                detail="Scope must be read, write, or actions.",
            )
        if request.decision not in {"once", "always", "deny"}:
            raise HTTPException(
                status_code=400,
                detail="Decision must be once, always, or deny.",
            )
        key = f"{repo}:{request.scope}"
        saved = config["permissions"].get(key)
        if request.decision == "deny":
            return {
                "authorized": False,
                "remembered": False,
                "repository": repo,
                "scope": request.scope,
            }
        if saved == "deny":
            raise HTTPException(
                status_code=403,
                detail=(
                    "Permission was previously denied for this repository and scope."
                ),
            )
        if saved == "always":
            return {
                "authorized": True,
                "remembered": True,
                "repository": repo,
                "scope": request.scope,
            }
        if request.decision == "always":
            config["permissions"][key] = "always"
            _save(config)
            return {
                "authorized": True,
                "remembered": True,
                "repository": repo,
                "scope": request.scope,
            }
        grant_id = secrets.token_urlsafe(24)
        with _lock:
            _once_grants[grant_id] = {
                "tenant": _tenant_id(),
                "repository": repo,
                "scope": request.scope,
                "expires_at": time.time() + 300,
            }
        return {
            "authorized": True,
            "remembered": False,
            "grant_id": grant_id,
            "repository": repo,
            "scope": request.scope,
        }

    @router.post("/authorize/consume/{grant_id}")
    def consume_grant(grant_id: str) -> dict[str, Any]:
        tenant = _tenant_id()
        with _lock:
            candidate = _once_grants.get(grant_id)
            grant = (
                _once_grants.pop(grant_id, None)
                if candidate and candidate.get("tenant") == tenant
                else None
            )
        if grant is None or grant.get("expires_at", 0) <= time.time():
            raise HTTPException(
                status_code=403,
                detail="One-time permission is invalid, expired, or already used.",
            )
        grant.pop("expires_at", None)
        return {"authorized": True, **grant}

    return router
