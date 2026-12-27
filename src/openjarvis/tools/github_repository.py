"""GitHub repository tools with per-repository permission enforcement."""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from typing import Any
from urllib.parse import quote

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _call_github(method: str, path: str, **kwargs: Any) -> Any:
    from openjarvis.server.github_repository_router import _github, _token

    return _github(method, path, token=_token(), **kwargs)


def _call_github_text(path: str) -> str:
    from openjarvis.server.github_repository_router import _token

    if not path.startswith("/repos/"):
        raise ValueError("Unsupported GitHub API path.")
    response = httpx.get(
        "https://api.github.com" + path,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
        follow_redirects=True,
    )
    response.raise_for_status()
    content = response.content
    if content.startswith(b"PK"):
        parts: list[str] = []
        remaining = 50000
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = sorted(
                name
                for name in archive.namelist()
                if name.lower().endswith(".txt")
            )
            for name in names:
                if remaining <= 0:
                    break
                with archive.open(name) as log_file:
                    chunk = log_file.read(remaining + 1)
                if len(chunk) > remaining:
                    chunk = chunk[:remaining]
                decoded = chunk.decode("utf-8", errors="replace")
                parts.append(decoded)
                remaining -= len(chunk)
        text = "\n\n".join(parts)
    else:
        text = response.text[:50000]
    return text[:50000]


def _authorize(repository: str, scope: str, grant_id: str = "") -> str:
    from openjarvis.server.github_repository_router import authorize_repository_action

    return authorize_repository_action(repository, scope, grant_id)


def _safe_branch_name(value: str) -> str:
    branch = value.strip()
    if (
        not branch
        or branch in {"main", "master"}
        or len(branch) > 120
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
        or ".." in branch
        or "//" in branch
        or branch.endswith(("/", "."))
        or branch.endswith(".lock")
    ):
        raise ValueError(
            "Use a valid feature branch name; main/master are not write targets."
        )
    return branch


def _repo_path(repository: str, suffix: str = "") -> str:
    parts = repository.strip().split("/")
    if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
        raise ValueError("Repository must be in owner/name format.")
    return f"/repos/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}{suffix}"


def _result(name: str, value: Any) -> ToolResult:
    return ToolResult(
        tool_name=name,
        content=json.dumps(value, ensure_ascii=False, indent=2),
        success=True,
        metadata={"provider": "github"},
    )


def _error(name: str, exc: Exception) -> ToolResult:
    return ToolResult(
        tool_name=name,
        content=f"GitHub operation blocked or failed: {exc}",
        success=False,
    )


@ToolRegistry.register("github_repository_list_files")
class GitHubRepositoryListFilesTool(BaseTool):
    tool_id = "github_repository_list_files"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List files and folders in a user-approved GitHub repository path. "
                "Only repositories explicitly enabled in Plugins are accessible. "
                "If permission is required, ask the user before retrying with a "
                "one-time grant."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {
                        "type": "string",
                        "description": "Repository in owner/name format.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Folder path, empty for repository root.",
                    },
                    "ref": {
                        "type": "string",
                        "description": (
                            "Branch, tag, or commit ref. Defaults to the repository "
                            "default branch."
                        ),
                    },
                    "grant_id": {
                        "type": "string",
                        "description": (
                            "One-time approval token supplied by the approval UI."
                        ),
                    },
                },
                "required": ["repository"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            path = str(params.get("path", "")).strip("/")
            if any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("Folder path must stay inside the repository.")
            suffix = "/contents" + ("/" + quote(path, safe="/") if path else "")
            query = {"ref": params["ref"]} if params.get("ref") else None
            data = _call_github("GET", _repo_path(repo, suffix), params=query)
            if isinstance(data, list):
                data = [
                    {
                        "name": item.get("name"),
                        "path": item.get("path"),
                        "type": item.get("type"),
                        "size": item.get("size"),
                    }
                    for item in data
                ]
            elif isinstance(data, dict):
                data = {
                    key: data.get(key)
                    for key in ("name", "path", "type", "size", "sha")
                }
            return _result(self.tool_id, data)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_read_file")
class GitHubRepositoryReadFileTool(BaseTool):
    tool_id = "github_repository_read_file"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read a text file from a user-approved GitHub repository. "
                "Repository access and read permission are checked on the server."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "path": {"type": "string"},
                    "ref": {"type": "string"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "path"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            path = str(params["path"]).strip("/")
            if not path or any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("A valid repository-relative file path is required.")
            query = {"ref": params["ref"]} if params.get("ref") else None
            data = _call_github(
                "GET",
                _repo_path(repo, "/contents/" + quote(path, safe="/")),
                params=query,
            )
            if data.get("encoding") == "base64" and data.get("content"):
                raw = base64.b64decode(data["content"])
                truncated = len(raw) > 50000
                text = raw[:50000].decode("utf-8", errors="replace")
                return _result(
                    self.tool_id,
                    {
                        "repository": repo,
                        "path": path,
                        "content": text,
                        "sha": data.get("sha"),
                        "truncated": truncated,
                    },
                )
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "path": path,
                    "content": data.get("content", ""),
                    "sha": data.get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_create_branch")
class GitHubRepositoryCreateBranchTool(BaseTool):
    tool_id = "github_repository_create_branch"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Create a new branch in an approved GitHub repository. Requires "
                "write permission; never targets or modifies the default branch."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "branch": {"type": "string"},
                    "base": {
                        "type": "string",
                        "description": (
                            "Existing base branch; defaults to the repository "
                            "default branch."
                        ),
                    },
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "branch"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            branch = _safe_branch_name(str(params["branch"]))
            repo_data = _call_github("GET", _repo_path(repo))
            base = str(params.get("base") or repo_data.get("default_branch") or "main")
            ref_data = _call_github(
                "GET",
                _repo_path(repo, "/git/ref/heads/" + quote(base, safe="/")),
            )
            sha = ref_data["object"]["sha"]
            created = _call_github(
                "POST",
                _repo_path(repo, "/git/refs"),
                json={"ref": "refs/heads/" + branch, "sha": sha},
            )
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "branch": branch,
                    "base": base,
                    "sha": created.get("object", {}).get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_update_file")
class GitHubRepositoryUpdateFileTool(BaseTool):
    tool_id = "github_repository_update_file"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Create or update a text file on a non-default feature branch in "
                "an approved GitHub repository. Requires write permission."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "message": {"type": "string"},
                    "branch": {"type": "string"},
                    "sha": {
                        "type": "string",
                        "description": (
                            "Existing file blob SHA for updates; omit to create a new file."
                        ),
                    },
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "path", "content", "message", "branch"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            path = str(params["path"]).strip("/")
            branch = _safe_branch_name(str(params["branch"]))
            if not path or any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("A valid repository-relative file path is required.")
            api_path = _repo_path(repo, "/contents/" + quote(path, safe="/"))
            content = str(params["content"])
            if len(content.encode("utf-8")) > 200000:
                raise ValueError("File content exceeds the 200 KB per-operation limit.")
            payload = {
                "message": str(params["message"])[:200],
                "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
                "branch": branch,
            }
            if params.get("sha"):
                payload["sha"] = str(params["sha"])
            updated = _call_github("PUT", api_path, json=payload)
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "path": path,
                    "branch": branch,
                    "commit_sha": updated.get("commit", {}).get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_create_pull_request")
class GitHubRepositoryCreatePullRequestTool(BaseTool):
    tool_id = "github_repository_create_pull_request"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Open a pull request from a feature branch in an approved GitHub "
                "repository. Requires write permission. This tool does not merge "
                "pull requests."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "head": {"type": "string"},
                    "base": {"type": "string"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "title", "head"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            head = _safe_branch_name(str(params["head"]))
            base = str(params.get("base") or "main").strip()
            if head == base:
                raise ValueError(
                    "Pull requests must come from a feature branch into a "
                    "different base branch."
                )
            data = _call_github(
                "POST",
                _repo_path(repo, "/pulls"),
                json={
                    "title": str(params["title"])[:250],
                    "body": str(params.get("body", "")),
                    "head": head,
                    "base": base,
                    "draft": True,
                },
            )
            return _result(
                self.tool_id,
                {
                    "number": data.get("number"),
                    "url": data.get("html_url"),
                    "state": data.get("state"),
                    "draft": data.get("draft"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_dispatch")
class GitHubActionsDispatchTool(BaseTool):
    tool_id = "github_actions_dispatch"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Dispatch a workflow in an approved GitHub repository. Requires "
                "the separate GitHub Actions permission. Never dispatches against "
                "an unapproved repository."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "workflow_id": {"type": "string"},
                    "ref": {"type": "string"},
                    "inputs": {"type": "object"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "workflow_id", "ref"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            workflow = str(params["workflow_id"]).strip()
            ref = _safe_branch_name(str(params["ref"]))
            if not workflow or "/" in workflow:
                raise ValueError("Specify a valid workflow ID.")
            _call_github(
                "POST",
                _repo_path(
                    repo,
                    "/actions/workflows/" + quote(workflow, safe="") + "/dispatches",
                ),
                json={
                    "ref": ref,
                    "inputs": params.get("inputs") or {},
                },
            )
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "workflow_id": workflow,
                    "ref": ref,
                    "dispatched": True,
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_list_issues")
class GitHubRepositoryListIssuesTool(BaseTool):
    tool_id = "github_repository_list_issues"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List issues in a user-approved GitHub repository. Pull requests "
                "are excluded from this issue list."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            limit = max(1, min(int(params.get("limit", 20)), 50))
            data = _call_github(
                "GET",
                _repo_path(repo, "/issues"),
                params={
                    "state": params.get("state", "open"),
                    "per_page": limit,
                },
            )
            issues = [
                {
                    "number": item.get("number"),
                    "title": item.get("title"),
                    "state": item.get("state"),
                    "url": item.get("html_url"),
                    "labels": [label.get("name") for label in item.get("labels", [])],
                }
                for item in data
                if isinstance(item, dict) and "pull_request" not in item
            ]
            return _result(self.tool_id, issues)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_list_pull_requests")
class GitHubRepositoryListPullRequestsTool(BaseTool):
    tool_id = "github_repository_list_pull_requests"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List pull requests in a user-approved GitHub repository, including "
                "branch names and review state."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            limit = max(1, min(int(params.get("limit", 20)), 50))
            data = _call_github(
                "GET",
                _repo_path(repo, "/pulls"),
                params={
                    "state": params.get("state", "open"),
                    "per_page": limit,
                },
            )
            prs = [
                {
                    "number": item.get("number"),
                    "title": item.get("title"),
                    "state": item.get("state"),
                    "draft": item.get("draft"),
                    "url": item.get("html_url"),
                    "head": item.get("head", {}).get("ref"),
                    "base": item.get("base", {}).get("ref"),
                }
                for item in data
                if isinstance(item, dict)
            ]
            return _result(self.tool_id, prs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_list_runs")
class GitHubActionsListRunsTool(BaseTool):
    tool_id = "github_actions_list_runs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List recent GitHub Actions workflow runs for an approved repository. "
                "Requires Actions permission."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "branch": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            limit = max(1, min(int(params.get("limit", 10)), 50))
            query = {"per_page": limit}
            if params.get("branch"):
                query["branch"] = str(params["branch"])
            data = _call_github("GET", _repo_path(repo, "/actions/runs"), params=query)
            runs = [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "conclusion": item.get("conclusion"),
                    "branch": item.get("head_branch"),
                    "url": item.get("html_url"),
                    "created_at": item.get("created_at"),
                }
                for item in data.get("workflow_runs", [])
            ]
            return _result(self.tool_id, runs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_get_run_jobs")
class GitHubActionsGetRunJobsTool(BaseTool):
    tool_id = "github_actions_get_run_jobs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Inspect jobs and step results for a GitHub Actions run in an "
                "approved repository. Requires Actions permission."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "run_id": {"type": "integer"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "run_id"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            run_id = int(params["run_id"])
            if run_id <= 0:
                raise ValueError("A valid workflow run ID is required.")
            data = _call_github("GET", _repo_path(repo, f"/actions/runs/{run_id}/jobs"))
            jobs = [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "conclusion": item.get("conclusion"),
                    "steps": [
                        {
                            "name": step.get("name"),
                            "status": step.get("status"),
                            "conclusion": step.get("conclusion"),
                        }
                        for step in item.get("steps", [])
                    ],
                }
                for item in data.get("jobs", [])
            ]
            return _result(self.tool_id, jobs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_get_job_logs")
class GitHubActionsGetJobLogsTool(BaseTool):
    tool_id = "github_actions_get_job_logs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read decoded logs for a GitHub Actions job in an approved repository. "
                "Requires Actions permission."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "job_id": {"type": "integer"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "job_id"],
            },
            category="github",
            timeout_seconds=45,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            job_id = int(params["job_id"])
            if job_id <= 0:
                raise ValueError("A valid workflow job ID is required.")
            logs = _call_github_text(_repo_path(repo, f"/actions/jobs/{job_id}/logs"))
            return ToolResult(
                tool_name=self.tool_id,
                content=logs or "(no log output)",
                success=True,
                metadata={"provider": "github", "truncated": len(logs) >= 50000},
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_get_issue")
class GitHubRepositoryGetIssueTool(BaseTool):
    tool_id = "github_repository_get_issue"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read an issue's title, description, state, labels and metadata "
                "in an approved GitHub repository."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "issue_number": {"type": "integer"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "issue_number"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            number = int(params["issue_number"])
            if number <= 0:
                raise ValueError("A valid issue number is required.")
            data = _call_github("GET", _repo_path(repo, f"/issues/{number}"))
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "number": number,
                    "title": data.get("title"),
                    "body": str(data.get("body") or "")[:20000],
                    "state": data.get("state"),
                    "url": data.get("html_url"),
                    "labels": [label.get("name") for label in data.get("labels", [])],
                    "comments": data.get("comments", 0),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_get_pull_request")
class GitHubRepositoryGetPullRequestTool(BaseTool):
    tool_id = "github_repository_get_pull_request"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read a pull request's description, state, draft status, source "
                "and target branches, and change statistics in an approved GitHub "
                "repository."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "pull_number": {"type": "integer"},
                    "grant_id": {"type": "string"},
                },
                "required": ["repository", "pull_number"],
            },
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            number = int(params["pull_number"])
            if number <= 0:
                raise ValueError("A valid pull request number is required.")
            data = _call_github("GET", _repo_path(repo, f"/pulls/{number}"))
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "number": number,
                    "title": data.get("title"),
                    "body": str(data.get("body") or "")[:20000],
                    "state": data.get("state"),
                    "draft": data.get("draft"),
                    "url": data.get("html_url"),
                    "head": data.get("head", {}).get("ref"),
                    "base": data.get("base", {}).get("ref"),
                    "changed_files": data.get("changed_files"),
                    "additions": data.get("additions"),
                    "deletions": data.get("deletions"),
                    "commits": data.get("commits"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)
++ tests/server/test_github_repository_router.py
"""Tests for GitHub repository plugin allowlisting and permission decisions."""

from __future__ import annotations

import pytest
import io
try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False
import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _call_github(method: str, path: str, **kwargs: Any) -> Any:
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
    response.raise_for_status()
    content = response.content
    if content.startswith(b"PK"):
        parts: list[str] = []
        remaining = 50000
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
        text = response.text[:50000]
    return text[:50000]


def _authorize(repository: str, scope: str, grant_id: str = "") -> str:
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

        )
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


        tool_name=name,
        content=json.dumps(value, ensure_ascii=False, indent=2),
        success=True,
        metadata={"provider": "github"},
    )


def _error(name: str, exc: Exception) -> ToolResult:
    return ToolResult(
        tool_name=name,
        content=f"GitHub operation blocked or failed: {exc}",
        success=False,
    )


@ToolRegistry.register("github_repository_list_files")
class GitHubRepositoryListFilesTool(BaseTool):
    tool_id = "github_repository_list_files"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List files and folders in a user-approved GitHub repository path. "
    client, state = github_client
    with pytest.raises(PermissionError, match="approval card"):
        authorize_repository_action("octocat/demo", "write")
    request_id = client.get("/v1/plugins/github/requests/pending").json()["requests"][
        0
    ]["id"]
    response = client.post(
        f"/v1/plugins/github/requests/{request_id}/decision",
        json={"decision": "always"},
                "path": {
                    "type": "string",
                    "description": "Folder path, empty for repository root.",
                },
                "ref": {
                    "type": "string",
                    "description": (
                        "Branch, tag, or commit ref. Defaults to the repository "
                        "default branch."
                    ),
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
import io
import json
import re
import zipfile
from typing import Any
from urllib.parse import quote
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

    if not path.startswith("/repos/"):
        raise ValueError("Unsupported GitHub API path.")
    response = httpx.get(
        "https://api.github.com" + path,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
        follow_redirects=True,
    )
    response.raise_for_status()
    content = response.content
    if content.startswith(b"PK"):
        parts: list[str] = []
        remaining = 50000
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
import io
import json
import re
import zipfile
from typing import Any
from urllib.parse import quote

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _call_github(method: str, path: str, **kwargs: Any) -> Any:
    from openjarvis.server.github_repository_router import _github, _token

    return _github(method, path, token=_token(), **kwargs)


def _call_github_text(path: str) -> str:
    from openjarvis.server.github_repository_router import _token

    if not path.startswith("/repos/"):
        raise ValueError("Unsupported GitHub API path.")
    response = httpx.get(
        "https://api.github.com" + path,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
        follow_redirects=True,
    )
    response.raise_for_status()
    content = response.content
    if content.startswith(b"PK"):
        parts: list[str] = []
        remaining = 50000
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = sorted(
                name
                for name in archive.namelist()
                if name.lower().endswith(".txt")
            )
            for name in names:
                if remaining <= 0:
                    break
                with archive.open(name) as log_file:
                    chunk = log_file.read(remaining + 1)
                if len(chunk) > remaining:
                    chunk = chunk[:remaining]
                decoded = chunk.decode("utf-8", errors="replace")
                parts.append(decoded)
                remaining -= len(chunk)
        text = "\n\n".join(parts)
    else:
        text = response.text[:50000]
    return text[:50000]


def _authorize(repository: str, scope: str, grant_id: str = "") -> str:
    from openjarvis.server.github_repository_router import authorize_repository_action

    return authorize_repository_action(repository, scope, grant_id)


def _safe_branch_name(value: str) -> str:
    branch = value.strip()
    if (
        not branch
        or branch in {"main", "master"}
        or len(branch) > 120
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
        or ".." in branch
        or "//" in branch
        or branch.endswith(("/", "."))
        or branch.endswith(".lock")
    ):
        raise ValueError(
            "Use a valid feature branch name; main/master are not write targets."
        )
    return branch


def _repo_path(repository: str, suffix: str = "") -> str:
    parts = repository.strip().split("/")
    if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
        raise ValueError("Repository must be in owner/name format.")
    return f"/repos/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}{suffix}"


def _result(name: str, value: Any) -> ToolResult:
    return ToolResult(
        tool_name=name,
        content=json.dumps(value, ensure_ascii=False, indent=2),
        success=True,
        metadata={"provider": "github"},
    )


def _error(name: str, exc: Exception) -> ToolResult:
    return ToolResult(
        tool_name=name,
        content=f"GitHub operation blocked or failed: {exc}",
        success=False,
    )


@ToolRegistry.register("github_repository_list_files")
class GitHubRepositoryListFilesTool(BaseTool):
    tool_id = "github_repository_list_files"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List files and folders in a user-approved GitHub repository path. "
                "Only repositories explicitly enabled in Plugins are accessible. "
                "If permission is required, ask the user before retrying with a "
                "one-time grant."
            ),
            parameters={"type": "object", "properties": {
                "repository": {
                    "type": "string",
                    "description": "Repository in owner/name format.",
                },
                "path": {
                    "type": "string",
                    "description": "Folder path, empty for repository root.",
                },
                "ref": {
                    "type": "string",
                    "description": (
                        "Branch, tag, or commit ref. Defaults to the repository "
                        "default branch."
                    ),
                },
                "grant_id": {
                    "type": "string",
                    "description": (
                        "One-time approval token supplied by the approval UI."
                    ),
                },
            }, "required": ["repository"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            path = str(params.get("path", "")).strip("/")
            if any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("Folder path must stay inside the repository.")
            suffix = "/contents" + ("/" + quote(path, safe="/") if path else "")
            query = {"ref": params["ref"]} if params.get("ref") else None
            data = _call_github("GET", _repo_path(repo, suffix), params=query)
            if isinstance(data, list):
                data = [
                    {
                        "name": item.get("name"),
                        "path": item.get("path"),
                        "type": item.get("type"),
                        "size": item.get("size"),
                    }
                    for item in data
                ]
            elif isinstance(data, dict):
                data = {
                    key: data.get(key)
                    for key in ("name", "path", "type", "size", "sha")
                }
            return _result(self.tool_id, data)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_read_file")
class GitHubRepositoryReadFileTool(BaseTool):
    tool_id = "github_repository_read_file"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read a text file from a user-approved GitHub repository. "
                "Repository access and read permission are checked on the server."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "path": {"type": "string"},
                "ref": {"type": "string"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "path"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            path = str(params["path"]).strip("/")
            if not path or any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("A valid repository-relative file path is required.")
            query = {"ref": params["ref"]} if params.get("ref") else None
            data = _call_github(
                "GET",
                _repo_path(repo, "/contents/" + quote(path, safe="/")),
                params=query,
            )
            if data.get("encoding") == "base64" and data.get("content"):
                raw = base64.b64decode(data["content"])
                truncated = len(raw) > 50000
                text = raw[:50000].decode("utf-8", errors="replace")
                return _result(self.tool_id, {
                    "repository": repo, "path": path, "content": text,
                    "sha": data.get("sha"), "truncated": truncated,
                })
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "path": path,
                    "content": data.get("content", ""),
                    "sha": data.get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_create_branch")
class GitHubRepositoryCreateBranchTool(BaseTool):
    tool_id = "github_repository_create_branch"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Create a new branch in an approved GitHub repository. Requires "
                "write permission; never targets or modifies the default branch."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "branch": {"type": "string"},
                "base": {
                    "type": "string",
                    "description": (
                        "Existing base branch; defaults to the repository "
                        "default branch."
                    ),
                },
                "grant_id": {"type": "string"},
            }, "required": ["repository", "branch"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            branch = _safe_branch_name(str(params["branch"]))
            repo_data = _call_github("GET", _repo_path(repo))
            base = str(params.get("base") or repo_data.get("default_branch") or "main")
            ref_data = _call_github(
                "GET",
                _repo_path(repo, "/git/ref/heads/" + quote(base, safe="/")),
            )
            sha = ref_data["object"]["sha"]
            created = _call_github(
                "POST",
                _repo_path(repo, "/git/refs"),
                json={"ref": "refs/heads/" + branch, "sha": sha},
            )
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "branch": branch,
                    "base": base,
                    "sha": created.get("object", {}).get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_update_file")
class GitHubRepositoryUpdateFileTool(BaseTool):
    tool_id = "github_repository_update_file"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Create or update a text file on a non-default feature branch in "
                "an approved GitHub repository. Requires write permission."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "message": {"type": "string"},
                "branch": {"type": "string"},
                "sha": {
                    "type": "string",
                    "description": (
                        "Existing file blob SHA for updates; omit to create a new file."
                    ),
                },
                "grant_id": {"type": "string"},
            }, "required": ["repository", "path", "content", "message", "branch"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            path = str(params["path"]).strip("/")
            branch = _safe_branch_name(str(params["branch"]))
            if not path or any(part in {".", ".."} for part in path.split("/")):
                raise ValueError("A valid repository-relative file path is required.")
            api_path = _repo_path(repo, "/contents/" + quote(path, safe="/"))
            content = str(params["content"])
            if len(content.encode("utf-8")) > 200000:
                raise ValueError("File content exceeds the 200 KB per-operation limit.")
            payload = {
                "message": str(params["message"])[:200],
                "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
                "branch": branch,
            }
            if params.get("sha"):
                payload["sha"] = str(params["sha"])
            updated = _call_github("PUT", api_path, json=payload)
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "path": path,
                    "branch": branch,
                    "commit_sha": updated.get("commit", {}).get("sha"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_create_pull_request")
class GitHubRepositoryCreatePullRequestTool(BaseTool):
    tool_id = "github_repository_create_pull_request"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Open a pull request from a feature branch in an approved GitHub "
                "repository. Requires write permission. This tool does not merge "
                "pull requests."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "head": {"type": "string"},
                "base": {"type": "string"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "title", "head"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "write", params.get("grant_id", ""))
            head = _safe_branch_name(str(params["head"]))
            base = str(params.get("base") or "main").strip()
            if head == base:
                raise ValueError(
                    "Pull requests must come from a feature branch into a "
                    "different base branch."
                )
            data = _call_github("POST", _repo_path(repo, "/pulls"), json={
                "title": str(params["title"])[:250],
                "body": str(params.get("body", "")),
                "head": head,
                "base": base,
                "draft": True,
            })
            return _result(
                self.tool_id,
                {
                    "number": data.get("number"),
                    "url": data.get("html_url"),
                    "state": data.get("state"),
                    "draft": data.get("draft"),
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_dispatch")
class GitHubActionsDispatchTool(BaseTool):
    tool_id = "github_actions_dispatch"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Dispatch a workflow in an approved GitHub repository. Requires "
                "the separate GitHub Actions permission. Never dispatches against "
                "an unapproved repository."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "workflow_id": {"type": "string"},
                "ref": {"type": "string"},
                "inputs": {"type": "object"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "workflow_id", "ref"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            workflow = str(params["workflow_id"]).strip()
            ref = _safe_branch_name(str(params["ref"]))
            if not workflow or "/" in workflow:
                raise ValueError("Specify a valid workflow ID.")
            _call_github(
                "POST",
                _repo_path(
                    repo,
                    "/actions/workflows/" + quote(workflow, safe="") + "/dispatches",
                ),
                json={
                "ref": ref,
                "inputs": params.get("inputs") or {},
            })
            return _result(
                self.tool_id,
                {
                    "repository": repo,
                    "workflow_id": workflow,
                    "ref": ref,
                    "dispatched": True,
                },
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_list_issues")
class GitHubRepositoryListIssuesTool(BaseTool):
    tool_id = "github_repository_list_issues"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List issues in a user-approved GitHub repository. Pull requests "
                "are excluded from this issue list."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "state": {"type": "string", "enum": ["open", "closed", "all"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "grant_id": {"type": "string"},
            }, "required": ["repository"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            limit = max(1, min(int(params.get("limit", 20)), 50))
            data = _call_github("GET", _repo_path(repo, "/issues"), params={
                "state": params.get("state", "open"), "per_page": limit,
            })
            issues = [
                {"number": item.get("number"), "title": item.get("title"),
                 "state": item.get("state"), "url": item.get("html_url"),
                 "labels": [label.get("name") for label in item.get("labels", [])]}
                for item in data
                if isinstance(item, dict) and "pull_request" not in item
            ]
            return _result(self.tool_id, issues)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_list_pull_requests")
class GitHubRepositoryListPullRequestsTool(BaseTool):
    tool_id = "github_repository_list_pull_requests"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List pull requests in a user-approved GitHub repository, including "
                "branch names and review state."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "state": {"type": "string", "enum": ["open", "closed", "all"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "grant_id": {"type": "string"},
            }, "required": ["repository"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            limit = max(1, min(int(params.get("limit", 20)), 50))
            data = _call_github("GET", _repo_path(repo, "/pulls"), params={
                "state": params.get("state", "open"), "per_page": limit,
            })
            prs = [
                {"number": item.get("number"), "title": item.get("title"),
                 "state": item.get("state"), "draft": item.get("draft"),
                 "url": item.get("html_url"),
                 "head": item.get("head", {}).get("ref"),
                 "base": item.get("base", {}).get("ref")}
                for item in data if isinstance(item, dict)
            ]
            return _result(self.tool_id, prs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_list_runs")
class GitHubActionsListRunsTool(BaseTool):
    tool_id = "github_actions_list_runs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "List recent GitHub Actions workflow runs for an approved repository. "
                "Requires Actions permission."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "branch": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "grant_id": {"type": "string"},
            }, "required": ["repository"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            limit = max(1, min(int(params.get("limit", 10)), 50))
            query = {"per_page": limit}
            if params.get("branch"):
                query["branch"] = str(params["branch"])
            data = _call_github("GET", _repo_path(repo, "/actions/runs"), params=query)
            runs = [
                {"id": item.get("id"), "name": item.get("name"),
                 "status": item.get("status"), "conclusion": item.get("conclusion"),
                 "branch": item.get("head_branch"), "url": item.get("html_url"),
                 "created_at": item.get("created_at")}
                for item in data.get("workflow_runs", [])
            ]
            return _result(self.tool_id, runs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_get_run_jobs")
class GitHubActionsGetRunJobsTool(BaseTool):
    tool_id = "github_actions_get_run_jobs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Inspect jobs and step results for a GitHub Actions run in an "
                "approved repository. Requires Actions permission."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "run_id": {"type": "integer"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "run_id"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            run_id = int(params["run_id"])
            if run_id <= 0:
                raise ValueError("A valid workflow run ID is required.")
            data = _call_github("GET", _repo_path(repo, f"/actions/runs/{run_id}/jobs"))
            jobs = [
                {"id": item.get("id"), "name": item.get("name"),
                 "status": item.get("status"), "conclusion": item.get("conclusion"),
                 "steps": [{"name": step.get("name"), "status": step.get("status"),
                            "conclusion": step.get("conclusion")}
                           for step in item.get("steps", [])]}
                for item in data.get("jobs", [])
            ]
            return _result(self.tool_id, jobs)
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_actions_get_job_logs")
class GitHubActionsGetJobLogsTool(BaseTool):
    tool_id = "github_actions_get_job_logs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read decoded logs for a GitHub Actions job in an approved repository. "
                "Requires Actions permission."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "job_id": {"type": "integer"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "job_id"]},
            category="github",
            timeout_seconds=45,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(
                params["repository"], "actions", params.get("grant_id", "")
            )
            job_id = int(params["job_id"])
            if job_id <= 0:
                raise ValueError("A valid workflow job ID is required.")
            logs = _call_github_text(_repo_path(repo, f"/actions/jobs/{job_id}/logs"))
            return ToolResult(
                tool_name=self.tool_id,
                content=logs or "(no log output)",
                success=True,
                metadata={"provider": "github", "truncated": len(logs) >= 50000},
            )
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_get_issue")
class GitHubRepositoryGetIssueTool(BaseTool):
    tool_id = "github_repository_get_issue"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read an issue's title, description, state, labels and metadata "
                "in an approved GitHub repository."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "issue_number": {"type": "integer"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "issue_number"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            number = int(params["issue_number"])
            if number <= 0:
                raise ValueError("A valid issue number is required.")
            data = _call_github("GET", _repo_path(repo, f"/issues/{number}"))
            return _result(self.tool_id, {
                "repository": repo, "number": number, "title": data.get("title"),
                "body": str(data.get("body") or "")[:20000],
                "state": data.get("state"), "url": data.get("html_url"),
                "labels": [label.get("name") for label in data.get("labels", [])],
                "comments": data.get("comments", 0),
            })
        except Exception as exc:
            return _error(self.tool_id, exc)


@ToolRegistry.register("github_repository_get_pull_request")
class GitHubRepositoryGetPullRequestTool(BaseTool):
    tool_id = "github_repository_get_pull_request"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read a pull request's description, state, draft status, source "
                "and target branches, and change statistics in an approved GitHub "
                "repository."
            ),
            parameters={"type": "object", "properties": {
                "repository": {"type": "string"},
                "pull_number": {"type": "integer"},
                "grant_id": {"type": "string"},
            }, "required": ["repository", "pull_number"]},
            category="github",
            timeout_seconds=30,
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            repo = _authorize(params["repository"], "read", params.get("grant_id", ""))
            number = int(params["pull_number"])
            if number <= 0:
                raise ValueError("A valid pull request number is required.")
            data = _call_github("GET", _repo_path(repo, f"/pulls/{number}"))
            return _result(self.tool_id, {
                "repository": repo, "number": number, "title": data.get("title"),
                "body": str(data.get("body") or "")[:20000],
                "state": data.get("state"), "draft": data.get("draft"),
                "url": data.get("html_url"),
                "head": data.get("head", {}).get("ref"),
                "base": data.get("base", {}).get("ref"),
                "changed_files": data.get("changed_files"),
                "additions": data.get("additions"),
                "deletions": data.get("deletions"),
                "commits": data.get("commits"),
            })
        except Exception as exc:
            return _error(self.tool_id, exc)
