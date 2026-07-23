from __future__ import annotations

import sqlite3

DISCOVERY_SCHEMA_VERSION = 1


def run_discovery_migrations(conn: sqlite3.Connection) -> None:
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
        _create_discovery_tables(conn)
        _set_schema_version(conn, 1)
    conn.commit()


def _schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'discovery_schema_version'").fetchone()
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
        VALUES ('discovery_schema_version', ?, datetime('now'))
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (str(version),),
    )


def _create_discovery_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS repository_scan_roots (
            root_id TEXT PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'user',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS repository_scan_runs (
            scan_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT (datetime('now')),
            completed_at TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS discovered_repositories (
            repo_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            primary_path TEXT NOT NULL,
            git_common_dir TEXT NOT NULL DEFAULT '',
            remote_identity TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'unknown',
            status TEXT NOT NULL DEFAULT 'new',
            metadata TEXT NOT NULL DEFAULT '{}',
            candidate_score TEXT NOT NULL DEFAULT '{}',
            ignored INTEGER NOT NULL DEFAULT 0,
            last_seen TEXT NOT NULL DEFAULT (datetime('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS repository_worktrees (
            worktree_id TEXT PRIMARY KEY,
            repo_id TEXT NOT NULL,
            path TEXT NOT NULL,
            branch TEXT NOT NULL DEFAULT '',
            head TEXT NOT NULL DEFAULT '',
            dirty INTEGER NOT NULL DEFAULT 0,
            git_common_dir TEXT NOT NULL DEFAULT '',
            metadata TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(repo_id, path),
            FOREIGN KEY(repo_id) REFERENCES discovered_repositories(repo_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS repository_remotes (
            remote_id TEXT PRIMARY KEY,
            repo_id TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            url_redacted TEXT NOT NULL DEFAULT '',
            host TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '',
            repo TEXT NOT NULL DEFAULT '',
            canonical_url TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'unknown',
            metadata TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(repo_id, name, canonical_url),
            FOREIGN KEY(repo_id) REFERENCES discovered_repositories(repo_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS repository_ignores (
            ignore_id TEXT PRIMARY KEY,
            repo_id TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS repository_intelligence (
            intelligence_id TEXT PRIMARY KEY,
            repo_id TEXT NOT NULL,
            packet TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(repo_id) REFERENCES discovered_repositories(repo_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS repository_research_results (
            result_id TEXT PRIMARY KEY,
            repo_id TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(repo_id) REFERENCES discovered_repositories(repo_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_sources (
            source_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            source_type TEXT NOT NULL,
            locator TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 0,
            trust_level TEXT NOT NULL DEFAULT 'untrusted',
            state TEXT NOT NULL DEFAULT 'added',
            permissions TEXT NOT NULL DEFAULT '[]',
            update_policy TEXT NOT NULL DEFAULT 'notify_only',
            pinned_version TEXT NOT NULL DEFAULT '',
            pinned_commit TEXT NOT NULL DEFAULT '',
            checksum TEXT NOT NULL DEFAULT '',
            detected_license TEXT NOT NULL DEFAULT 'unknown',
            provenance TEXT NOT NULL DEFAULT '{}',
            last_inspected TEXT NOT NULL DEFAULT '',
            last_updated TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(source_type, locator)
        );

        CREATE TABLE IF NOT EXISTS skill_source_versions (
            version_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            version_label TEXT NOT NULL DEFAULT '',
            commit_sha TEXT NOT NULL DEFAULT '',
            tree_hash TEXT NOT NULL DEFAULT '',
            checksum TEXT NOT NULL DEFAULT '',
            metadata TEXT NOT NULL DEFAULT '{}',
            rollback_snapshot TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_source_files (
            file_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            version_id TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL,
            file_type TEXT NOT NULL DEFAULT '',
            checksum TEXT NOT NULL DEFAULT '',
            executable INTEGER NOT NULL DEFAULT 0,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_source_permissions (
            permission_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            permission TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '',
            approved INTEGER NOT NULL DEFAULT 0,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_source_reviews (
            review_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            version_id TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL,
            findings TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_source_updates (
            update_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            from_version TEXT NOT NULL DEFAULT '',
            to_version TEXT NOT NULL DEFAULT '',
            changed_files TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS terminal_recipes (
            recipe_id TEXT PRIMARY KEY,
            command_text TEXT NOT NULL,
            parsed TEXT NOT NULL DEFAULT '{}',
            state TEXT NOT NULL DEFAULT 'added',
            risk_level TEXT NOT NULL DEFAULT 'review',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS skill_usage_events (
            event_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            project_id TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS skill_outcomes (
            outcome_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            project_id TEXT NOT NULL DEFAULT '',
            outcome TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS source_quarantine (
            quarantine_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            version_id TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            checksum TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'quarantined',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(source_id) REFERENCES skill_sources(source_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_discovered_repositories_status
            ON discovered_repositories(status, ignored, updated_at);
        CREATE INDEX IF NOT EXISTS idx_repository_worktrees_repo
            ON repository_worktrees(repo_id);
        CREATE INDEX IF NOT EXISTS idx_repository_remotes_repo
            ON repository_remotes(repo_id);
        CREATE INDEX IF NOT EXISTS idx_skill_sources_state
            ON skill_sources(state, enabled, updated_at);
        CREATE INDEX IF NOT EXISTS idx_terminal_recipes_state
            ON terminal_recipes(state, updated_at);
        """
    )
