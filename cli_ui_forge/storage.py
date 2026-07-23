from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .brain.migrations import run_migrations
from .brain.repository import BrainRepository
from .discovery.migrations import run_discovery_migrations
from .discovery.repository import DiscoveryRepository
from .safety import redact_mapping
from .studio.migrations import run_studio_migrations
from .studio.repository import StudioRepository


class Storage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connect().close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS generations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_id TEXT NOT NULL,
                app_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        run_migrations(conn)
        run_studio_migrations(conn)
        run_discovery_migrations(conn)
        conn.commit()
        return conn

    def brain(self) -> BrainRepository:
        return BrainRepository(self.path)

    def studio(self) -> StudioRepository:
        return StudioRepository(self.path)

    def discovery(self) -> DiscoveryRepository:
        return DiscoveryRepository(self.path)

    def record_analysis(self, payload: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO analyses (id, payload, created_at) VALUES (?, ?, datetime('now'))",
                (payload.get("analysis_id", "default"), json.dumps(payload)),
            )

    def record_generation(self, payload: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO generations (analysis_id, app_id, payload, created_at) VALUES (?, ?, ?, datetime('now'))",
                (
                    payload.get("analysis_id", "default"),
                    payload.get("app_id", "generated"),
                    json.dumps(payload),
                ),
            )

    def list_generations(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT analysis_id, app_id, payload FROM generations ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def load_settings(self, key: str = "local_ai") -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return {}
        payload = json.loads(str(row["payload"]))
        return payload if isinstance(payload, dict) else {}

    def save_settings(self, payload: dict[str, Any], key: str = "local_ai") -> None:
        redacted = redact_mapping(payload)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, payload, updated_at) VALUES (?, ?, datetime('now'))",
                (key, json.dumps(redacted)),
            )

    def append_history(self, project_id: str, payload: dict[str, Any]) -> None:
        redacted = redact_mapping(payload)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO assistant_history (project_id, payload, created_at) VALUES (?, ?, datetime('now'))",
                (project_id, json.dumps(redacted)),
            )

    def get_history(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM assistant_history WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in reversed(rows):
            payload = json.loads(str(row["payload"]))
            if isinstance(payload, dict):
                result.append(payload)
        return result

    def clear_history(self, project_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM assistant_history WHERE project_id = ?", (project_id,))
        self.record_audit({"event": "history_cleared", "project_id": project_id})

    def record_audit(self, payload: dict[str, Any]) -> None:
        event = str(payload.get("event", "audit_event"))[:120]
        redacted = redact_mapping(payload)
        redacted.pop("prompt", None)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_events (event, payload, created_at) VALUES (?, ?, datetime('now'))",
                (event, json.dumps(redacted)),
            )
