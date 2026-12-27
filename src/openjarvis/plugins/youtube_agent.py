"""Persistent opt-in state for the bundled YouTube Agent plugin."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from openjarvis.core.paths import get_config_dir


def _state_path() -> Path:
    return get_config_dir() / "plugins" / "youtube-agent.json"


def is_enabled() -> bool:
    """Return the persisted plugin state (disabled unless explicitly enabled)."""
    path = _state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("enabled") is True
    except (OSError, ValueError, TypeError):
        return os.environ.get("OPENJARVIS_YOUTUBE_AGENT", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }


def set_enabled(enabled: bool) -> None:
    """Atomically persist plugin state beneath the user's OpenJarvis home."""
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix="youtube-agent-", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"enabled": bool(enabled)}, stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        Path(temp_name).replace(path)
    except Exception:
        try:
            Path(temp_name).unlink(missing_ok=True)
        except OSError:
            pass
        raise
