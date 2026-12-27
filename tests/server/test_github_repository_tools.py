"""Tests for GitHub repository tools and branch safety."""

from __future__ import annotations

from openjarvis.tools.github_repository import (
    GitHubRepositoryCreateBranchTool,
    GitHubRepositoryReadFileTool,
)


def test_read_file_checks_repository_permission(monkeypatch):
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
    assert result.success is True
    assert "Hello" in result.content
    assert calls == [("octocat/demo", "read")]


def test_create_branch_never_creates_main_or_master(monkeypatch):
    from openjarvis.tools import github_repository as tools

    monkeypatch.setattr(tools, "_authorize", lambda repo, scope, grant="": repo)
    result = GitHubRepositoryCreateBranchTool().execute(
        repository="octocat/demo",
        branch="main",
    )
    assert result.success is False
    assert "feature branch" in result.content


def test_write_tool_uses_write_permission(monkeypatch):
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
    GitHubRepositoryCreateBranchTool,
    GitHubRepositoryReadFileTool,
)


def test_read_file_checks_repository_permission(monkeypatch):
    from openjarvis.tools import github_repository as tools

    calls = []
    def authorize(repo, scope, grant=""):
        calls.append((repo, scope))
        return repo

    monkeypatch.setattr(tools, "_authorize", authorize)
    monkeypatch.setattr(tools, "_call_github", lambda method, path, **kwargs: {
        "encoding": "base64",
        "content": "SGVsbG8=",
        "sha": "blob-sha",
    })
    result = GitHubRepositoryReadFileTool().execute(
        repository="octocat/demo", path="README.md"
    )
    assert result.success is True
    assert "Hello" in result.content
    assert calls == [("octocat/demo", "read")]


def test_create_branch_never_creates_main_or_master(monkeypatch):
    from openjarvis.tools import github_repository as tools

    monkeypatch.setattr(tools, "_authorize", lambda repo, scope, grant="": repo)
    result = GitHubRepositoryCreateBranchTool().execute(
        repository="octocat/demo",
        branch="main",
    )
    assert result.success is False
    assert "feature branch" in result.content


def test_write_tool_uses_write_permission(monkeypatch):
    from openjarvis.tools import github_repository as tools

    calls = []
    def authorize(repo, scope, grant=""):
        calls.append((repo, scope))
        return repo

    monkeypatch.setattr(tools, "_authorize", authorize)
    monkeypatch.setattr(tools, "_call_github", lambda method, path, **kwargs: {
        "commit": {"sha": "commit-sha"}
    })
    from openjarvis.tools.github_repository import GitHubRepositoryUpdateFileTool

    result = GitHubRepositoryUpdateFileTool().execute(
        repository="octocat/demo",
        path="src/example.py",
        content="print('hello')",
        message="Add example",
        branch="feature/example",
    )
    assert result.success is True
    assert calls == [("octocat/demo", "write")]
