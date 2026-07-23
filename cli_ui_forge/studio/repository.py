from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from cli_ui_forge.determinism import deterministic_id, stable_json
from cli_ui_forge.safety import redact_mapping

from .migrations import STUDIO_SCHEMA_VERSION, run_studio_migrations
from .models import StudioProject


class StudioRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            run_studio_migrations(conn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def status(self) -> dict[str, Any]:
        with self._connect() as conn:
            run_studio_migrations(conn)
            project_count = conn.execute("SELECT COUNT(*) FROM studio_projects").fetchone()[0]
            ledger_count = conn.execute("SELECT COUNT(*) FROM studio_provenance_ledger").fetchone()[0]
            latest = conn.execute("SELECT updated_at FROM studio_projects ORDER BY updated_at DESC LIMIT 1").fetchone()
        return {
            "schema_version": STUDIO_SCHEMA_VERSION,
            "projects": int(project_count),
            "provenance_records": int(ledger_count),
            "latest_project_update": str(latest["updated_at"]) if latest else "",
        }

    def upsert_project(
        self,
        *,
        project_id: str,
        name: str,
        intake: dict[str, Any],
        xray: dict[str, Any],
        capability_schema: dict[str, Any],
        blueprints: list[dict[str, Any]],
        generated_source_dir: str,
        build_report: dict[str, Any],
        status: str = "analyzed",
        selected_blueprint_id: str = "simple",
    ) -> StudioProject:
        with self._connect() as conn:
            run_studio_migrations(conn)
            conn.execute(
                """
                INSERT INTO studio_projects (
                    project_id, name, source_type, original_source, source_fingerprint, intake, xray,
                    capability_schema, blueprints, selected_blueprint_id, generated_source_dir, build_report,
                    status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(project_id) DO UPDATE SET
                    name = excluded.name,
                    intake = excluded.intake,
                    xray = excluded.xray,
                    capability_schema = excluded.capability_schema,
                    blueprints = excluded.blueprints,
                    selected_blueprint_id = excluded.selected_blueprint_id,
                    generated_source_dir = excluded.generated_source_dir,
                    build_report = excluded.build_report,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    name[:160],
                    str(intake.get("source_type", ""))[:80],
                    str(intake.get("original_source", ""))[:2000],
                    str(intake.get("source_fingerprint", "")),
                    stable_json(redact_mapping(intake)),
                    stable_json(redact_mapping(xray)),
                    stable_json(redact_mapping(capability_schema)),
                    stable_json(redact_mapping({"blueprints": blueprints})["blueprints"]),
                    selected_blueprint_id[:120],
                    generated_source_dir,
                    stable_json(redact_mapping(build_report)),
                    status[:80],
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM studio_projects WHERE project_id = ?", (project_id,)).fetchone()
        return self._project_from_row(row)

    def list_projects(self, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_studio_migrations(conn)
            rows = conn.execute("SELECT * FROM studio_projects ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._project_from_row(row).to_dict() for row in rows]

    def get_project(self, project_id: str) -> StudioProject:
        with self._connect() as conn:
            run_studio_migrations(conn)
            row = conn.execute("SELECT * FROM studio_projects WHERE project_id = ?", (project_id,)).fetchone()
        if not row:
            raise ValueError("Studio project not found.")
        return self._project_from_row(row)

    def record_audit(self, project_id: str, event_type: str, payload: dict[str, Any]) -> str:
        audit_id = deterministic_id(
            "studio_audit", {"project_id": project_id, "event_type": event_type, "payload": payload}
        )
        with self._connect() as conn:
            run_studio_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO studio_audit_events (audit_id, project_id, event_type, payload)
                VALUES (?, ?, ?, ?)
                """,
                (audit_id, project_id, event_type[:120], stable_json(redact_mapping(payload))),
            )
            conn.commit()
        return audit_id

    def list_audit(self, project_id: str, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_studio_migrations(conn)
            rows = conn.execute(
                "SELECT * FROM studio_audit_events WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [dict(row) | {"payload": json.loads(str(row["payload"]))} for row in rows]

    def _project_from_row(self, row: sqlite3.Row) -> StudioProject:
        return StudioProject(
            project_id=str(row["project_id"]),
            name=str(row["name"]),
            intake=json.loads(str(row["intake"])),
            xray=json.loads(str(row["xray"])),
            capability_schema=json.loads(str(row["capability_schema"])),
            blueprints=json.loads(str(row["blueprints"])),
            selected_blueprint_id=str(row["selected_blueprint_id"]),
            generated_source_dir=str(row["generated_source_dir"]),
            build_report=json.loads(str(row["build_report"])),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
