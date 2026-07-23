from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 3


def run_migrations(conn: sqlite3.Connection) -> None:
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
        _create_core_tables(conn)
        _set_schema_version(conn, 1)
    if current < 2:
        _create_retrieval_tables(conn)
        _set_schema_version(conn, 2)
    if current < 3:
        _create_snapshot_tables(conn)
        _set_schema_version(conn, 3)
    conn.commit()


def _schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'memory_schema_version'").fetchone()
    except sqlite3.OperationalError:
        return 0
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
        VALUES ('memory_schema_version', ?, datetime('now'))
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (str(version),),
    )


def _create_core_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_events (
            event_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            application_id TEXT NOT NULL DEFAULT '',
            episode_id TEXT NOT NULL DEFAULT '',
            event_type TEXT NOT NULL,
            trust_level TEXT NOT NULL,
            payload TEXT NOT NULL,
            provenance TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(source_hash)
        );

        CREATE TABLE IF NOT EXISTS memory_episodes (
            episode_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            application_id TEXT NOT NULL,
            source_fingerprint TEXT NOT NULL,
            framework TEXT NOT NULL DEFAULT 'unknown',
            language TEXT NOT NULL DEFAULT 'unknown',
            analysis_schema TEXT NOT NULL,
            help_evidence TEXT NOT NULL DEFAULT '',
            user_corrections TEXT NOT NULL DEFAULT '[]',
            generator_config TEXT NOT NULL DEFAULT '{}',
            generated_files TEXT NOT NULL DEFAULT '[]',
            execution_results TEXT NOT NULL DEFAULT '[]',
            failures TEXT NOT NULL DEFAULT '[]',
            repairs TEXT NOT NULL DEFAULT '[]',
            user_feedback TEXT NOT NULL DEFAULT '[]',
            confirmation_status TEXT NOT NULL DEFAULT 'unconfirmed',
            model_prompt_versions TEXT NOT NULL DEFAULT '{}',
            skill_versions TEXT NOT NULL DEFAULT '[]',
            evaluation_scores TEXT NOT NULL DEFAULT '{}',
            outcome TEXT NOT NULL DEFAULT 'pending',
            summary TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(project_id, application_id, source_fingerprint)
        );

        CREATE TABLE IF NOT EXISTS memory_artifacts (
            artifact_id TEXT PRIMARY KEY,
            episode_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            artifact_type TEXT NOT NULL,
            name TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            metadata TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(episode_id) REFERENCES memory_episodes(episode_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS memory_facts (
            fact_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            statement TEXT NOT NULL,
            framework TEXT NOT NULL DEFAULT '',
            language TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0,
            applicability TEXT NOT NULL DEFAULT '{}',
            creation_method TEXT NOT NULL DEFAULT 'deterministic_reflection',
            last_evaluation TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'candidate',
            version TEXT NOT NULL DEFAULT '0.1.0',
            trust_level TEXT NOT NULL,
            provenance TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS memory_fact_evidence (
            fact_id TEXT NOT NULL,
            episode_id TEXT NOT NULL,
            evidence_role TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(fact_id, episode_id, evidence_role),
            FOREIGN KEY(fact_id) REFERENCES memory_facts(fact_id) ON DELETE CASCADE,
            FOREIGN KEY(episode_id) REFERENCES memory_episodes(episode_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS memory_feedback (
            feedback_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            feedback_type TEXT NOT NULL,
            rating TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            trust_level TEXT NOT NULL DEFAULT 'user_confirmed',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS memory_candidates (
            candidate_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            candidate_type TEXT NOT NULL,
            title TEXT NOT NULL,
            statement TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '{}',
            proposed_change TEXT NOT NULL DEFAULT '{}',
            evidence TEXT NOT NULL DEFAULT '[]',
            risks TEXT NOT NULL DEFAULT '[]',
            required_evaluations TEXT NOT NULL DEFAULT '[]',
            supporting_episode_ids TEXT NOT NULL DEFAULT '[]',
            contradicting_episode_ids TEXT NOT NULL DEFAULT '[]',
            confidence REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'candidate',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS memory_candidate_evidence (
            candidate_id TEXT NOT NULL,
            episode_id TEXT NOT NULL,
            evidence_role TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(candidate_id, episode_id, evidence_role),
            FOREIGN KEY(candidate_id) REFERENCES memory_candidates(candidate_id) ON DELETE CASCADE,
            FOREIGN KEY(episode_id) REFERENCES memory_episodes(episode_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS memory_evaluations (
            evaluation_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            dataset_version TEXT NOT NULL,
            baseline_result TEXT NOT NULL DEFAULT '{}',
            candidate_result TEXT NOT NULL DEFAULT '{}',
            metric_values TEXT NOT NULL DEFAULT '{}',
            failures TEXT NOT NULL DEFAULT '[]',
            model_used TEXT NOT NULL DEFAULT '',
            prompt_version TEXT NOT NULL DEFAULT '',
            retrieval_configuration TEXT NOT NULL DEFAULT '{}',
            skill_configuration TEXT NOT NULL DEFAULT '{}',
            runtime_ms INTEGER NOT NULL DEFAULT 0,
            memory_bytes INTEGER NOT NULL DEFAULT 0,
            reproducibility TEXT NOT NULL DEFAULT '{}',
            passed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(candidate_id) REFERENCES memory_candidates(candidate_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS memory_skill_versions (
            skill_id TEXT NOT NULL,
            version TEXT NOT NULL,
            status TEXT NOT NULL,
            origin TEXT NOT NULL,
            trust_level TEXT NOT NULL,
            manifest TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY(skill_id, version)
        );

        CREATE TABLE IF NOT EXISTS memory_skill_usage (
            usage_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            episode_id TEXT NOT NULL DEFAULT '',
            skill_id TEXT NOT NULL,
            version TEXT NOT NULL,
            purpose TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS memory_tombstones (
            tombstone_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )


def _create_retrieval_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_retrieval_log (
            retrieval_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            query TEXT NOT NULL,
            filters TEXT NOT NULL DEFAULT '{}',
            result_ids TEXT NOT NULL DEFAULT '[]',
            backend TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_search_fts
            USING fts5(item_id, item_type, project_id, trust_level, title, body, tokenize='porter unicode61')
            """
        )
        fts5 = "yes"
    except sqlite3.OperationalError:
        fts5 = "no"
    conn.execute(
        """
        INSERT INTO schema_meta (key, value, updated_at)
        VALUES ('memory_fts5_available', ?, datetime('now'))
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (fts5,),
    )


def _create_snapshot_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            path TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            active_skill_versions TEXT NOT NULL DEFAULT '[]',
            configuration TEXT NOT NULL DEFAULT '{}',
            integrity_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
