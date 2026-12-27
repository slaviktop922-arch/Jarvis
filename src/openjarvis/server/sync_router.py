"""Account-scoped synchronization for web client settings and chats."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from openjarvis.core.paths import get_config_dir, get_tenant_subject
from openjarvis.security.file_utils import secure_create


class SyncState(BaseModel):
    version: int = 1
    settings: dict[str, Any] = {}
    conversations: dict[str, Any] = {}
    activeId: str | None = None
    updatedAt: str | None = None


class SyncDatabase:
    def __init__(self) -> None:
        db_path = get_config_dir() / "sync.db"
        secure_create(db_path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS sync_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                state_json TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )"""
        )
        self._db.commit()

    def get(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT state_json, revision, updated_at FROM sync_state WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        try:
            state = json.loads(row["state_json"])
        except json.JSONDecodeError:
            return None
        return {
            "state": state,
            "revision": int(row["revision"]),
            "updatedAt": row["updated_at"],
        }

    def put(self, state: dict[str, Any]) -> dict[str, Any]:
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            row = self._db.execute(
                "SELECT revision FROM sync_state WHERE id = 1"
            ).fetchone()
            revision = int(row["revision"]) + 1 if row else 1
            self._db.execute(
                """INSERT INTO sync_state (id, state_json, revision, updated_at)
                   VALUES (1, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       state_json = excluded.state_json,
                       revision = excluded.revision,
                       updated_at = excluded.updated_at""",
                (json.dumps(state, ensure_ascii=False), revision, updated_at),
            )
            self._db.commit()
        return {"state": state, "revision": revision, "updatedAt": updated_at}


_databases: dict[Path, SyncDatabase] = {}
_database_lock = threading.Lock()


def _get_database() -> SyncDatabase:
    db_path = get_config_dir()
    # get_config_dir() already incorporates the tenant subject for multi-user
    # servers, so cache one database per account directory.
    with _database_lock:
        database = _databases.get(db_path)
        if database is None:
            database = SyncDatabase()
            _databases[db_path] = database
        return database


def create_sync_router() -> APIRouter:
    router = APIRouter(prefix="/api/sync", tags=["sync"])

    def require_subject(request: Request) -> str:
        subject = get_tenant_subject() or getattr(request.state, "user_id", None)
        if not subject:
            raise HTTPException(status_code=401, detail="Google sign-in required")
        return str(subject)

    @router.get("/state")
    async def get_state(request: Request) -> JSONResponse:
        require_subject(request)
        value = _get_database().get()
        return JSONResponse(
            value,
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/state")
    async def put_state(request: Request, body: SyncState) -> JSONResponse:
        require_subject(request)
        value = _get_database().put(body.model_dump())
        return JSONResponse(
            value,
            headers={"Cache-Control": "no-store"},
        )

    return router
