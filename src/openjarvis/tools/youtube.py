"""YouTube search and public video metadata tools for Jarvis."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_BASE = "https://www.youtube.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "Chrome/120 Safari/537.36"
    )
}


def _video_id(value: str) -> str | None:
    value = (value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    try:
        parsed = urlparse(value if "://" in value else "https://" + value)
        host = parsed.netloc.lower().split(":")[0]
        if host.endswith("youtu.be"):
            candidate = parsed.path.strip("/").split("/")[0]
        elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
            if parsed.path == "/watch":
                candidate = parse_qs(parsed.query).get("v", [""])[0]
            else:
                parts = [p for p in parsed.path.split("/") if p]
                candidate = (
                    parts[1]
                    if len(parts) > 1 and parts[0] in {"shorts", "embed", "live"}
                    else ""
                )
        else:
            return None
        return candidate if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None
    except Exception:
        return None


def _extract_json_after(html: str, marker: str) -> dict[str, Any] | None:
    start = html.find(marker)
    if start < 0:
        return None
    start = html.find("{", start + len(marker))
    if start < 0:
        return None
    depth = 0
    quoted = False
    escaped = False
    for pos in range(start, min(len(html), start + 8_000_000)):
        char = html[pos]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start : pos + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _text(value: Any) -> str:
    if isinstance(value, dict):
        if "simpleText" in value:
            return str(value["simpleText"])
        runs = value.get("runs")
        if isinstance(runs, list):
            return "".join(
                str(item.get("text", "")) for item in runs if isinstance(item, dict)
            )
    return ""


@ToolRegistry.register("youtube_search")
class YouTubeSearchTool(BaseTool):
    tool_id = "youtube_search"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="youtube_search",
            description=(
                "Search YouTube videos by a natural-language query. Return titles, "
                "channel names, URLs and view counts when available."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What videos to find"},
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
            category="media",
            timeout_seconds=20,
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        query = str(params.get("query", "")).strip()
        if not query:
            return ToolResult(
                tool_name=self.tool_id,
                content="Укажи, какие видео искать.",
                success=False,
            )
        limit = max(1, min(int(params.get("max_results", 5)), 10))
        try:
            response = httpx.get(
                f"{_BASE}/results",
                params={"search_query": query},
                headers=_HEADERS,
                timeout=15,
                follow_redirects=True,
            )
            response.raise_for_status()
            data = _extract_json_after(
                response.text, "var ytInitialData = "
            ) or _extract_json_after(response.text, "ytInitialData = ")
            if not data:
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        "YouTube не вернул данные поиска. Попробуй другой запрос "
                        "или повтори позже."
                    ),
                    success=False,
                )
            results: list[str] = []
            seen: set[str] = set()

            def walk(node: Any) -> None:
                if len(results) >= limit or not isinstance(node, (dict, list)):
                    return
                if isinstance(node, dict):
                    renderer = node.get("videoRenderer")
                    if isinstance(renderer, dict):
                        video_id = str(renderer.get("videoId", ""))
                        if (
                            re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
                            and video_id not in seen
                        ):
                            seen.add(video_id)
                            title = _text(renderer.get("title")) or "Без названия"
                            channel = _text(renderer.get("ownerText")) or _text(
                                renderer.get("longBylineText")
                            )
                            views = _text(renderer.get("viewCountText"))
                            published = _text(renderer.get("publishedTimeText"))
                            url = f"https://www.youtube.com/watch?v={video_id}"
                            results.append(
                                (
                                    f"{len(results) + 1}. **{title}**\n"
                                    f"   Канал: {channel or 'не указан'} | "
                                    f"Просмотры: {views or 'нет данных'} | "
                                    f"Дата: {published or 'не указана'}\n"
                                    f"   {url}"
                                )
                            )
                    for child in node.values():
                        walk(child)
                else:
                    for child in node:
                        walk(child)

            walk(data)
            if not results:
                return ToolResult(
                    tool_name=self.tool_id,
                    content=f"По запросу «{query}» видео не найдены.",
                    success=True,
                    metadata={"query": query, "count": 0},
                )
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Результаты поиска YouTube: {query}\n\n"
                + "\n\n".join(results),
                metadata={"query": query, "count": len(results)},
            )
        except httpx.HTTPError as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Ошибка обращения к YouTube: {exc}",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Не удалось обработать результаты YouTube: {exc}",
                success=False,
            )


@ToolRegistry.register("youtube_video_info")
class YouTubeVideoInfoTool(BaseTool):
    tool_id = "youtube_video_info"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="youtube_video_info",
            description=(
                "Get public metadata for a YouTube video from its URL or "
                "11-character video ID, including title, creator, thumbnail "
                "and canonical URL."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "video": {
                        "type": "string",
                        "description": "YouTube URL or video ID",
                    }
                },
                "required": ["video"],
            },
            category="media",
            timeout_seconds=15,
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        video = str(params.get("video", "")).strip()
        vid = _video_id(video)
        if not vid:
            return ToolResult(
                tool_name=self.tool_id,
                content="Это не похоже на корректную ссылку или ID видео YouTube.",
                success=False,
            )
        url = f"https://www.youtube.com/watch?v={vid}"
        try:
            response = httpx.get(
                "https://www.youtube.com/oembed",
                params={"url": url, "format": "json"},
                headers=_HEADERS,
                timeout=12,
            )
            response.raise_for_status()
            data = response.json()
            content = (
                f"Видео: {data.get('title', 'Без названия')}\n"
                f"Канал: {data.get('author_name', 'не указан')}\n"
                f"Ссылка: {url}\n"
                f"Миниатюра: {data.get('thumbnail_url', '')}\n"
                (
                    "Примечание: публичный oEmbed не предоставляет точное число "
                    "просмотров, лайков или длительность."
                )
            )
            return ToolResult(
                tool_name=self.tool_id,
                content=content,
                metadata={
                    "video_id": vid,
                    "url": url,
                    "title": data.get("title"),
                    "author": data.get("author_name"),
                    "thumbnail_url": data.get("thumbnail_url"),
                },
            )
        except httpx.HTTPStatusError as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=(
                    "YouTube не предоставил публичную информацию об этом видео "
                    f"(HTTP {exc.response.status_code}). Проверь ссылку и доступность ролика."
                ),
                success=False,
            )
        except httpx.HTTPError as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Не удалось получить информацию о видео: {exc}",
                success=False,
            )


@ToolRegistry.register("youtube_open_video")
class YouTubeOpenVideoTool(BaseTool):
    tool_id = "youtube_open_video"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="youtube_open_video",
            description=(
                "Resolve a YouTube URL or video ID into a safe canonical watch "
                "URL so Jarvis can share the link with the user."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "video": {
                        "type": "string",
                        "description": "YouTube URL or video ID",
                    }
                },
                "required": ["video"],
            },
            category="media",
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        vid = _video_id(str(params.get("video", "")))
        if not vid:
            return ToolResult(
                tool_name=self.tool_id,
                content="Укажи корректную ссылку или ID видео YouTube.",
                success=False,
            )
        url = f"https://www.youtube.com/watch?v={vid}"
        return ToolResult(
            tool_name=self.tool_id,
            content=f"Открой видео: {url}",
            metadata={"url": url, "video_id": vid},
        )
