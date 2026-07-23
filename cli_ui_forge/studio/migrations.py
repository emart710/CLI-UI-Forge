from __future__ import annotations

import sqlite3

STUDIO_SCHEMA_VERSION = 1


def run_studio_migrations(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    current = _schema_version(conn)
    if current < 1:
        _create_studio_tables(conn)
        _set_schema_version(conn, 1)
    conn.commit()


def _schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'studio_schema_version'").fetchone()
    if not row:
        return 0
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return 0


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        """
        INSERT INTO schema_meta (key, value, updated_at)
        VALUES ('studio_schema_version', ?, datetime('now'))
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (str(version),),
    )


def _create_studio_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS studio_projects (
            project_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            source_type TEXT NOT NULL,
            original_source TEXT NOT NULL,
            source_fingerprint TEXT NOT NULL,
            intake TEXT NOT NULL,
            xray TEXT NOT NULL,
            capability_schema TEXT NOT NULL,
            blueprints TEXT NOT NULL,
            selected_blueprint_id TEXT NOT NULL DEFAULT '',
            generated_source_dir TEXT NOT NULL DEFAULT '',
            build_report TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'analyzed',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(source_fingerprint)
        );

        CREATE TABLE IF NOT EXISTS studio_provenance_ledger (
            ledger_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            source_repository TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '',
            source_commit TEXT NOT NULL DEFAULT '',
            original_file_path TEXT NOT NULL DEFAULT '',
            destination_file_path TEXT NOT NULL DEFAULT '',
            license TEXT NOT NULL DEFAULT '',
            copyright_notice TEXT NOT NULL DEFAULT '',
            changes_made TEXT NOT NULL DEFAULT '',
            reason_for_reuse TEXT NOT NULL DEFAULT '',
            compatibility_decision TEXT NOT NULL DEFAULT '',
            reviewer TEXT NOT NULL DEFAULT '',
            approval TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(project_id) REFERENCES studio_projects(project_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS studio_audit_events (
            audit_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(project_id) REFERENCES studio_projects(project_id) ON DELETE CASCADE
        );
        """
    )
