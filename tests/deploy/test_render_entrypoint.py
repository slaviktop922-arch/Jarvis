"""Tests for the container startup wrapper used by hosted deployments."""

import json
import os
import subprocess
import sys
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parents[2] / "deploy/docker/render-entrypoint.py"


def _run_entrypoint(
    tmp_path: Path,
    args: list[str],
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_jarvis = fake_bin / "jarvis"
    fake_jarvis.write_text(
        "#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    fake_jarvis.chmod(0o755)
    test_env = os.environ.copy()
    for key in (
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "OPENJARVIS_API_KEY",
        "OPENROUTER_API_KEY",
    ):
        test_env.pop(key, None)
    test_env.update(env)
    test_env["PATH"] = f"{fake_bin}{os.pathsep}{test_env['PATH']}"
    return subprocess.run(
        [sys.executable, str(ENTRYPOINT), *args],
        check=True,
        capture_output=True,
        env=test_env,
        text=True,
    )


def test_entrypoint_uses_platform_port_and_logs_secret_presence_only(
    tmp_path: Path,
) -> None:
    result = _run_entrypoint(
        tmp_path,
        ["serve", "--host", "0.0.0.0", "--port", "8000", "--engine", "cloud"],
        {
            "PORT": "10000",
            "GEMINI_API_KEY": "gemini-secret-value",
            "OPENJARVIS_API_KEY": "jarvis-secret-value",
        },
    )

    assert json.loads(result.stdout) == [
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "10000",
        "--engine",
        "cloud",
    ]
    assert "PORT=10000" in result.stderr
    assert "GEMINI_API_KEY=set" in result.stderr
    assert "GOOGLE_API_KEY=missing" in result.stderr
    assert "OPENJARVIS_API_KEY=set" in result.stderr
    assert "gemini-secret-value" not in result.stderr
    assert "jarvis-secret-value" not in result.stderr


def test_entrypoint_reports_missing_cloud_key_and_adds_bind_host(
    tmp_path: Path,
) -> None:
    result = _run_entrypoint(
        tmp_path,
        ["serve", "--engine", "cloud"],
        {"PORT": "12345"},
    )

    assert json.loads(result.stdout) == [
        "serve",
        "--engine",
        "cloud",
        "--port",
        "12345",
        "--host",
        "0.0.0.0",
    ]
    assert "GEMINI_API_KEY=missing" in result.stderr
    assert "GOOGLE_API_KEY=missing" in result.stderr
    assert "OPENJARVIS_API_KEY=missing" in result.stderr
    assert "no provider API key is set" in result.stderr


def test_entrypoint_accepts_legacy_command_with_leading_jarvis(
    tmp_path: Path,
) -> None:
    result = _run_entrypoint(
        tmp_path,
        ["jarvis", "serve", "--host", "0.0.0.0", "--port", "8000"],
        {"PORT": "10000", "GEMINI_API_KEY": "test-key"},
    )

    assert json.loads(result.stdout) == [
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "10000",
    ]
