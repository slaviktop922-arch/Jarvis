"""Public release information for the in-app update center."""

from __future__ import annotations

import os
import time
from importlib import metadata
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/update-center", tags=["updates"])

_RELEASES_URL = (
    "https://api.github.com/repos/slaviktop922-arch/Jarvis/releases?per_page=10"
)
_CACHE_TTL = 300.0
_cache: dict[str, Any] = {"expires": 0.0, "value": None}


def _current_version() -> str:
    configured = os.environ.get("OPENJARVIS_BUILD_VERSION", "").strip()
    if configured:
        return configured
    try:
        return metadata.version("openjarvis")
    except metadata.PackageNotFoundError:
        return "unknown"


@router.get("")
async def update_center() -> dict[str, Any]:
    now = time.monotonic()
    cached = _cache.get("value")
    if cached is not None and float(_cache.get("expires", 0.0)) > now:
        return cached

    timeout = httpx.Timeout(10.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        try:
            response = await client.get(
                _RELEASES_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            response.raise_for_status()
            raw = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Could not check published Jarvis updates.",
            ) from exc

    if not isinstance(raw, list):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned an invalid release catalogue.",
        )

    releases: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        assets = item.get("assets")
        releases.append(
            {
                "tag": str(item.get("tag_name") or ""),
                "name": str(
                    item.get("name") or item.get("tag_name") or "Jarvis release"
                ),
                "body": str(item.get("body") or "")[:12000],
                "prerelease": bool(item.get("prerelease")),
                "published_at": item.get("published_at"),
                "url": str(item.get("html_url") or ""),
                "assets": [
                    {
                        "name": str(asset.get("name") or ""),
                        "size": int(asset.get("size") or 0),
                        "url": str(asset.get("browser_download_url") or ""),
                    }
                    for asset in assets
                    if isinstance(asset, dict) and asset.get("browser_download_url")
                ] if isinstance(assets, list) else [],
            }
        )

    result = {
        "current_version": _current_version(),
        "latest": releases[0] if releases else None,
        "releases": releases,
        "web_updates": "automatic",
        "checked_at": int(time.time()),
    }
    _cache["expires"] = now + _CACHE_TTL
    _cache["value"] = result
    return result
