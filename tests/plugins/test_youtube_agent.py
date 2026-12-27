from pathlib import Path

from openjarvis.tools.youtube import _video_id


def test_video_id_accepts_id_and_supported_urls():
    expected = "dQw4w9WgXcQ"
    assert _video_id(expected) == expected
    assert _video_id(f"https://www.youtube.com/watch?v={expected}") == expected
    assert _video_id(f"https://youtu.be/{expected}") == expected
    assert _video_id(f"https://www.youtube.com/shorts/{expected}") == expected


def test_video_id_rejects_untrusted_or_malformed_urls():
    assert _video_id("https://example.com/watch?v=dQw4w9WgXcQ") is None
    assert _video_id("not-a-video-id") is None


def test_bundled_youtube_skill_exists_and_has_frontmatter():
    skill = (
        Path(__file__).parents[2]
        / "src/openjarvis/skills/data/youtube-agent/SKILL.md"
    )
    content = skill.read_text(encoding="utf-8")
    assert content.startswith("---\n")
    assert "name: youtube-agent" in content
    assert "youtube_search" in content


def test_plugin_enabled_state_is_persisted(monkeypatch, tmp_path):
    from openjarvis.plugins import youtube_agent

    monkeypatch.setattr(youtube_agent, "get_config_dir", lambda: tmp_path)
    assert youtube_agent.is_enabled() is False
    youtube_agent.set_enabled(True)
    assert youtube_agent.is_enabled() is True
    youtube_agent.set_enabled(False)
    assert youtube_agent.is_enabled() is False
