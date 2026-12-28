"""Regression tests for runtime attachment of GitHub repository tools."""

from __future__ import annotations

from types import SimpleNamespace


def _name(tool):
    return getattr(getattr(tool, "spec", None), "name", None)


def test_github_tools_are_attached_to_model_and_executor():
    from openjarvis.server.app import (
        _GITHUB_REPOSITORY_TOOL_NAMES,
        _attach_github_repository_tools_to_agent,
    )

    agent = SimpleNamespace(
        _tools=[],
        _executor=SimpleNamespace(_tools={}),
        _system_prompt="You are Jarvis.",
        _skill_few_shot_examples=[],
        agent_id="test-agent",
    )

    attached = _attach_github_repository_tools_to_agent(agent)

    assert set(attached) == set(_GITHUB_REPOSITORY_TOOL_NAMES)
    model_tools = {_name(tool): tool for tool in agent._tools}
    assert set(_GITHUB_REPOSITORY_TOOL_NAMES).issubset(model_tools)
    for name in _GITHUB_REPOSITORY_TOOL_NAMES:
        assert agent._executor._tools[name] is model_tools[name]
    assert any(
        "Do not answer" in example
        for example in agent._skill_few_shot_examples
    )


def test_github_attachment_reuses_executor_instance_in_both_tables():
    from openjarvis.server.app import _attach_github_repository_tools_to_agent
    from openjarvis.tools.github_repository import GitHubRepositoryListFilesTool

    model_instance = GitHubRepositoryListFilesTool()
    executor_instance = GitHubRepositoryListFilesTool()
    agent = SimpleNamespace(
        _tools=[model_instance],
        _executor=SimpleNamespace(
            _tools={"github_repository_list_files": executor_instance}
        ),
        _system_prompt="",
        _skill_few_shot_examples=[],
    )

    _attach_github_repository_tools_to_agent(agent)

    matching = [
        tool
        for tool in agent._tools
        if _name(tool) == "github_repository_list_files"
    ]
    assert len(matching) == 1
    assert matching[0] is executor_instance
    assert agent._executor._tools["github_repository_list_files"] is executor_instance
