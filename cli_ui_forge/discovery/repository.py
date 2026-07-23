from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, cast

from cli_ui_forge.determinism import deterministic_id, stable_json
from cli_ui_forge.safety import redact_mapping

from .migrations import DISCOVERY_SCHEMA_VERSION, run_discovery_migrations


class DiscoveryRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            run_discovery_migrations(conn)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def status(self) -> dict[str, Any]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            latest = conn.execute("SELECT * FROM repository_scan_runs ORDER BY started_at DESC LIMIT 1").fetchone()
            enabled_roots = conn.execute("SELECT COUNT(*) FROM repository_scan_roots WHERE enabled = 1").fetchone()[0]
            repositories = conn.execute("SELECT COUNT(*) FROM discovered_repositories").fetchone()[0]
            ignored = conn.execute("SELECT COUNT(*) FROM discovered_repositories WHERE ignored = 1").fetchone()[0]
            worktrees = conn.execute("SELECT COUNT(*) FROM repository_worktrees").fetchone()[0]
            sources = conn.execute("SELECT COUNT(*) FROM skill_sources").fetchone()[0]
            enabled_sources = conn.execute("SELECT COUNT(*) FROM skill_sources WHERE enabled = 1").fetchone()[0]
        return {
            "schema_version": DISCOVERY_SCHEMA_VERSION,
            "enabled_scan_roots": int(enabled_roots),
            "repositories": int(repositories),
            "ignored_repositories": int(ignored),
            "worktrees": int(worktrees),
            "skill_sources": int(sources),
            "enabled_skill_sources": int(enabled_sources),
            "latest_scan": self._scan_from_row(latest) if latest else {},
            "active_scan": False,
        }

    def list_scan_roots(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        where = "" if include_disabled else "WHERE enabled = 1"
        with self._connect() as conn:
            run_discovery_migrations(conn)
            rows = conn.execute(f"SELECT * FROM repository_scan_roots {where} ORDER BY path").fetchall()
        return [dict(row) for row in rows]

    def add_scan_root(self, path: str, *, source: str = "user", enabled: bool = True) -> dict[str, Any]:
        root_id = deterministic_id("scan_root", {"path": path})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT INTO repository_scan_roots (root_id, path, enabled, source, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT(path) DO UPDATE SET
                    enabled = excluded.enabled,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (root_id, path, int(enabled), source[:80]),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM repository_scan_roots WHERE path = ?", (path,)).fetchone()
        return dict(row)

    def remove_scan_root(self, root: str) -> bool:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            cursor = conn.execute("DELETE FROM repository_scan_roots WHERE root_id = ? OR path = ?", (root, root))
            conn.commit()
        return cursor.rowcount > 0

    def record_scan_run(self, summary: dict[str, Any]) -> None:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO repository_scan_runs (scan_id, status, started_at, completed_at, payload)
                VALUES (
                    ?,
                    ?,
                    COALESCE((SELECT started_at FROM repository_scan_runs WHERE scan_id = ?), datetime('now')),
                    datetime('now'),
                    ?
                )
                """,
                (
                    str(summary["scan_id"]),
                    str(summary.get("status", "completed"))[:80],
                    str(summary["scan_id"]),
                    stable_json(redact_mapping(summary)),
                ),
            )
            conn.commit()

    def upsert_repository(self, repo: dict[str, Any]) -> None:
        metadata = redact_mapping(_dict_payload(repo.get("metadata")))
        score = redact_mapping(_dict_payload(repo.get("candidate_score")))
        with self._connect() as conn:
            run_discovery_migrations(conn)
            existing = conn.execute(
                "SELECT ignored, status FROM discovered_repositories WHERE repo_id = ?", (repo["repo_id"],)
            ).fetchone()
            existing_status = str(existing["status"]) if existing else ""
            status = (
                existing_status if existing_status in {"ignored", "never_suggest"} else str(repo.get("status", "new"))
            )
            conn.execute(
                """
                INSERT INTO discovered_repositories (
                    repo_id, display_name, fingerprint, primary_path, git_common_dir, remote_identity,
                    visibility, status, metadata, candidate_score, ignored, last_seen, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, 0), datetime('now'), datetime('now'))
                ON CONFLICT(repo_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    fingerprint = excluded.fingerprint,
                    primary_path = excluded.primary_path,
                    git_common_dir = excluded.git_common_dir,
                    remote_identity = excluded.remote_identity,
                    visibility = excluded.visibility,
                    metadata = excluded.metadata,
                    candidate_score = excluded.candidate_score,
                    last_seen = excluded.last_seen,
                    updated_at = excluded.updated_at
                """,
                (
                    str(repo["repo_id"]),
                    str(repo.get("display_name", ""))[:160],
                    str(repo.get("fingerprint", "")),
                    str(repo.get("primary_path", "")),
                    str(repo.get("git_common_dir", "")),
                    str(repo.get("remote_identity", "")),
                    str(repo.get("visibility", "unknown"))[:80],
                    status[:80],
                    stable_json(metadata),
                    stable_json(score),
                    int(existing["ignored"]) if existing else 0,
                ),
            )
            for worktree in repo.get("worktrees", []):
                if isinstance(worktree, dict):
                    self._upsert_worktree(conn, str(repo["repo_id"]), worktree)
            for remote in repo.get("remotes", []):
                if isinstance(remote, dict):
                    self._upsert_remote(conn, str(repo["repo_id"]), remote)
            conn.commit()

    def list_repositories(
        self, *, include_ignored: bool = False, view: str = "", limit: int = 200
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 1000))
        where = [] if include_ignored else ["ignored = 0"]
        params: list[Any] = []
        if view == "ignored":
            where = ["ignored = 1"]
        elif view == "local-only":
            where.append("remote_identity = ''")
        elif view == "remote-linked":
            where.append("remote_identity != ''")
        sql_where = f"WHERE {' AND '.join(where)}" if where else ""
        with self._connect() as conn:
            run_discovery_migrations(conn)
            rows = conn.execute(
                f"SELECT * FROM discovered_repositories {sql_where} ORDER BY updated_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [self._repository_from_row(row, with_children=False) for row in rows]

    def get_repository(self, repo_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            row = conn.execute("SELECT * FROM discovered_repositories WHERE repo_id = ?", (repo_id,)).fetchone()
            if not row:
                raise ValueError("Repository was not found.")
            payload = self._repository_from_row(row, with_children=False)
            payload["worktrees"] = [
                self._worktree_from_row(item)
                for item in conn.execute(
                    "SELECT * FROM repository_worktrees WHERE repo_id = ? ORDER BY path", (repo_id,)
                ).fetchall()
            ]
            payload["remotes"] = [
                self._remote_from_row(item)
                for item in conn.execute(
                    "SELECT * FROM repository_remotes WHERE repo_id = ? ORDER BY name", (repo_id,)
                ).fetchall()
            ]
            intelligence = conn.execute(
                "SELECT * FROM repository_intelligence WHERE repo_id = ? ORDER BY updated_at DESC LIMIT 1", (repo_id,)
            ).fetchone()
            payload["intelligence"] = json.loads(str(intelligence["packet"])) if intelligence else {}
        return payload

    def latest_intelligence(self, repo_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            row = conn.execute(
                "SELECT packet FROM repository_intelligence WHERE repo_id = ? ORDER BY updated_at DESC LIMIT 1",
                (repo_id,),
            ).fetchone()
        if not row:
            return {}
        payload = json.loads(str(row["packet"]))
        return payload if isinstance(payload, dict) else {}

    def ignore_repository(self, repo_id: str, reason: str = "user") -> None:
        ignore_id = deterministic_id("repo_ignore", {"repo_id": repo_id, "reason": reason})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                "UPDATE discovered_repositories SET ignored = 1, status = 'ignored', updated_at = datetime('now') WHERE repo_id = ?",
                (repo_id,),
            )
            if conn.total_changes == 0:
                raise ValueError("Repository was not found.")
            conn.execute(
                """
                INSERT OR IGNORE INTO repository_ignores (ignore_id, repo_id, reason)
                VALUES (?, ?, ?)
                """,
                (ignore_id, repo_id, reason[:500]),
            )
            conn.commit()

    def unignore_repository(self, repo_id: str) -> None:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                "UPDATE discovered_repositories SET ignored = 0, status = 'new', updated_at = datetime('now') WHERE repo_id = ?",
                (repo_id,),
            )
            conn.commit()

    def upsert_intelligence(self, repo_id: str, packet: dict[str, Any]) -> str:
        intelligence_id = deterministic_id("repo_intel", {"repo_id": repo_id})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT INTO repository_intelligence (intelligence_id, repo_id, packet, updated_at)
                VALUES (?, ?, ?, datetime('now'))
                ON CONFLICT(intelligence_id) DO UPDATE SET
                    packet = excluded.packet,
                    updated_at = excluded.updated_at
                """,
                (intelligence_id, repo_id, stable_json(redact_mapping(packet))),
            )
            conn.commit()
        return intelligence_id

    def record_research_result(self, repo_id: str, payload: dict[str, Any]) -> str:
        result_id = deterministic_id("repo_research", {"repo_id": repo_id, "payload": payload})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO repository_research_results (result_id, repo_id, payload)
                VALUES (?, ?, ?)
                """,
                (result_id, repo_id, stable_json(redact_mapping(payload))),
            )
            conn.commit()
        return result_id

    def add_skill_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        source_id = payload.get("source_id") or deterministic_id(
            "source", {"type": payload.get("source_type", "REFERENCE_ONLY"), "locator": payload.get("locator", "")}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT INTO skill_sources (
                    source_id, name, source_type, locator, description, purpose, tags, enabled, trust_level,
                    state, permissions, update_policy, pinned_version, pinned_commit, checksum,
                    detected_license, provenance, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(source_type, locator) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    purpose = excluded.purpose,
                    tags = excluded.tags,
                    update_policy = excluded.update_policy,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    str(source_id),
                    str(payload.get("name") or "Skill source")[:160],
                    str(payload.get("source_type") or "REFERENCE_ONLY")[:80],
                    str(payload.get("locator") or "")[:2000],
                    str(payload.get("description") or "")[:1000],
                    str(payload.get("purpose") or "")[:1000],
                    stable_json(payload.get("tags") if isinstance(payload.get("tags"), list) else []),
                    int(bool(payload.get("enabled", False))),
                    str(payload.get("trust_level") or "untrusted")[:80],
                    str(payload.get("state") or "added")[:80],
                    stable_json(payload.get("permissions") if isinstance(payload.get("permissions"), list) else []),
                    str(payload.get("update_policy") or "notify_only")[:80],
                    str(payload.get("pinned_version") or "")[:120],
                    str(payload.get("pinned_commit") or "")[:120],
                    str(payload.get("checksum") or "")[:128],
                    str(payload.get("detected_license") or "unknown")[:120],
                    stable_json(redact_mapping(_dict_payload(payload.get("provenance")))),
                    str(payload.get("notes") or "")[:2000],
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM skill_sources WHERE source_type = ? AND locator = ?",
                (payload.get("source_type") or "REFERENCE_ONLY", payload.get("locator") or ""),
            ).fetchone()
        return self._source_from_row(row)

    def update_skill_source(self, source_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_skill_source(source_id)
        merged = {**existing, **updates, "source_id": source_id}
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                UPDATE skill_sources SET
                    name = ?, description = ?, purpose = ?, tags = ?, enabled = ?, trust_level = ?,
                    state = ?, permissions = ?, update_policy = ?, pinned_version = ?, pinned_commit = ?,
                    checksum = ?, detected_license = ?, provenance = ?, last_inspected = ?,
                    last_updated = ?, notes = ?, updated_at = datetime('now')
                WHERE source_id = ?
                """,
                (
                    str(merged.get("name") or "")[:160],
                    str(merged.get("description") or "")[:1000],
                    str(merged.get("purpose") or "")[:1000],
                    stable_json(merged.get("tags") if isinstance(merged.get("tags"), list) else []),
                    int(bool(merged.get("enabled", False))),
                    str(merged.get("trust_level") or "untrusted")[:80],
                    str(merged.get("state") or "added")[:80],
                    stable_json(merged.get("permissions") if isinstance(merged.get("permissions"), list) else []),
                    str(merged.get("update_policy") or "notify_only")[:80],
                    str(merged.get("pinned_version") or "")[:120],
                    str(merged.get("pinned_commit") or "")[:120],
                    str(merged.get("checksum") or "")[:128],
                    str(merged.get("detected_license") or "unknown")[:120],
                    stable_json(redact_mapping(_dict_payload(merged.get("provenance")))),
                    str(merged.get("last_inspected") or "")[:80],
                    str(merged.get("last_updated") or "")[:80],
                    str(merged.get("notes") or "")[:2000],
                    source_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM skill_sources WHERE source_id = ?", (source_id,)).fetchone()
        return self._source_from_row(row)

    def list_skill_sources(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            rows = conn.execute("SELECT * FROM skill_sources ORDER BY updated_at DESC").fetchall()
        return [self._source_from_row(row) for row in rows]

    def get_skill_source(self, source_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            row = conn.execute("SELECT * FROM skill_sources WHERE source_id = ?", (source_id,)).fetchone()
            if not row:
                raise ValueError("Skill source was not found.")
            source = self._source_from_row(row)
            source["versions"] = [
                dict(item) | {"metadata": json.loads(str(item["metadata"]))}
                for item in conn.execute(
                    "SELECT * FROM skill_source_versions WHERE source_id = ? ORDER BY created_at DESC", (source_id,)
                ).fetchall()
            ]
            source["reviews"] = [
                dict(item) | {"findings": json.loads(str(item["findings"]))}
                for item in conn.execute(
                    "SELECT * FROM skill_source_reviews WHERE source_id = ? ORDER BY created_at DESC", (source_id,)
                ).fetchall()
            ]
            source["quarantine"] = [
                dict(item)
                for item in conn.execute(
                    "SELECT * FROM source_quarantine WHERE source_id = ? ORDER BY created_at DESC", (source_id,)
                ).fetchall()
            ]
            source["updates"] = [
                dict(item) | {"changed_files": json.loads(str(item["changed_files"]))}
                for item in conn.execute(
                    "SELECT * FROM skill_source_updates WHERE source_id = ? ORDER BY created_at DESC", (source_id,)
                ).fetchall()
            ]
        return source

    def delete_skill_source(self, source_id: str) -> None:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            cursor = conn.execute("DELETE FROM skill_sources WHERE source_id = ?", (source_id,))
            conn.commit()
        if cursor.rowcount == 0:
            raise ValueError("Skill source was not found.")

    def record_source_version(self, source_id: str, payload: dict[str, Any]) -> str:
        version_id = payload.get("version_id") or deterministic_id(
            "source_version",
            {
                "source_id": source_id,
                "commit": payload.get("commit_sha", ""),
                "checksum": payload.get("checksum", ""),
                "tree": payload.get("tree_hash", ""),
            },
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_source_versions (
                    version_id, source_id, version_label, commit_sha, tree_hash, checksum, metadata, rollback_snapshot
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(version_id),
                    source_id,
                    str(payload.get("version_label") or "")[:120],
                    str(payload.get("commit_sha") or "")[:120],
                    str(payload.get("tree_hash") or "")[:128],
                    str(payload.get("checksum") or "")[:128],
                    stable_json(redact_mapping(_dict_payload(payload.get("metadata")))),
                    stable_json(redact_mapping(_dict_payload(payload.get("rollback_snapshot")))),
                ),
            )
            conn.commit()
        return str(version_id)

    def record_source_file(self, source_id: str, version_id: str, payload: dict[str, Any]) -> str:
        file_id = deterministic_id(
            "source_file", {"source_id": source_id, "version_id": version_id, "path": payload.get("path", "")}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO skill_source_files (
                    file_id, source_id, version_id, path, file_type, checksum, executable, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    source_id,
                    version_id,
                    str(payload.get("path") or "")[:1000],
                    str(payload.get("file_type") or "")[:80],
                    str(payload.get("checksum") or "")[:128],
                    int(bool(payload.get("executable", False))),
                    stable_json(redact_mapping(_dict_payload(payload.get("metadata")))),
                ),
            )
            conn.commit()
        return file_id

    def record_source_permission(
        self, source_id: str, permission: str, *, scope: str = "", approved: bool = False
    ) -> str:
        permission_id = deterministic_id(
            "source_permission", {"source_id": source_id, "permission": permission, "scope": scope}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO skill_source_permissions (permission_id, source_id, permission, scope, approved)
                VALUES (?, ?, ?, ?, ?)
                """,
                (permission_id, source_id, permission[:120], scope[:160], int(approved)),
            )
            conn.commit()
        return permission_id

    def record_source_review(self, source_id: str, payload: dict[str, Any]) -> str:
        review_id = deterministic_id("source_review", {"source_id": source_id, "payload": payload})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_source_reviews (review_id, source_id, version_id, decision, findings)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    review_id,
                    source_id,
                    str(payload.get("version_id") or "")[:160],
                    str(payload.get("decision") or "review")[:80],
                    stable_json(payload.get("findings") if isinstance(payload.get("findings"), list) else []),
                ),
            )
            conn.commit()
        return review_id

    def record_source_update(self, source_id: str, payload: dict[str, Any]) -> str:
        update_id = deterministic_id("source_update", {"source_id": source_id, "payload": payload})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_source_updates (
                    update_id, source_id, from_version, to_version, changed_files, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    update_id,
                    source_id,
                    str(payload.get("from_version") or "")[:120],
                    str(payload.get("to_version") or "")[:120],
                    stable_json(payload.get("changed_files") if isinstance(payload.get("changed_files"), list) else []),
                    str(payload.get("status") or "pending")[:80],
                ),
            )
            conn.commit()
        return update_id

    def record_quarantine(self, source_id: str, version_id: str, path: str, checksum: str) -> str:
        quarantine_id = deterministic_id(
            "source_quarantine", {"source_id": source_id, "version_id": version_id, "checksum": checksum}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO source_quarantine (quarantine_id, source_id, version_id, path, checksum)
                VALUES (?, ?, ?, ?, ?)
                """,
                (quarantine_id, source_id, version_id, path, checksum),
            )
            conn.commit()
        return quarantine_id

    def add_terminal_recipe(
        self, command_text: str, parsed: dict[str, Any], *, state: str, risk_level: str
    ) -> dict[str, Any]:
        recipe_id = deterministic_id("recipe", {"command": command_text})
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT INTO terminal_recipes (recipe_id, command_text, parsed, state, risk_level, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(recipe_id) DO UPDATE SET
                    parsed = excluded.parsed,
                    state = excluded.state,
                    risk_level = excluded.risk_level,
                    updated_at = excluded.updated_at
                """,
                (recipe_id, command_text[:2000], stable_json(redact_mapping(parsed)), state[:80], risk_level[:80]),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM terminal_recipes WHERE recipe_id = ?", (recipe_id,)).fetchone()
        return self._recipe_from_row(row)

    def list_terminal_recipes(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            rows = conn.execute("SELECT * FROM terminal_recipes ORDER BY updated_at DESC").fetchall()
        return [self._recipe_from_row(row) for row in rows]

    def get_terminal_recipe(self, recipe_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            run_discovery_migrations(conn)
            row = conn.execute("SELECT * FROM terminal_recipes WHERE recipe_id = ?", (recipe_id,)).fetchone()
        if not row:
            raise ValueError("Terminal recipe was not found.")
        return self._recipe_from_row(row)

    def record_usage_event(self, source_id: str, project_id: str, payload: dict[str, Any]) -> str:
        event_id = deterministic_id(
            "source_usage", {"source_id": source_id, "project_id": project_id, "payload": payload}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_usage_events (event_id, source_id, project_id, payload)
                VALUES (?, ?, ?, ?)
                """,
                (event_id, source_id, project_id[:160], stable_json(redact_mapping(payload))),
            )
            conn.commit()
        return event_id

    def record_outcome(self, source_id: str, project_id: str, outcome: str, payload: dict[str, Any]) -> str:
        outcome_id = deterministic_id(
            "source_outcome", {"source_id": source_id, "project_id": project_id, "outcome": outcome, "payload": payload}
        )
        with self._connect() as conn:
            run_discovery_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO skill_outcomes (outcome_id, source_id, project_id, outcome, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (outcome_id, source_id, project_id[:160], outcome[:80], stable_json(redact_mapping(payload))),
            )
            conn.commit()
        return outcome_id

    def _upsert_worktree(self, conn: sqlite3.Connection, repo_id: str, worktree: dict[str, Any]) -> None:
        path = str(worktree.get("path") or "")
        worktree_id = str(
            worktree.get("worktree_id") or deterministic_id("worktree", {"repo_id": repo_id, "path": path})
        )
        conn.execute(
            """
            INSERT INTO repository_worktrees (worktree_id, repo_id, path, branch, head, dirty, git_common_dir, metadata, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(repo_id, path) DO UPDATE SET
                branch = excluded.branch,
                head = excluded.head,
                dirty = excluded.dirty,
                git_common_dir = excluded.git_common_dir,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            """,
            (
                worktree_id,
                repo_id,
                path,
                str(worktree.get("branch") or "")[:160],
                str(worktree.get("head") or "")[:120],
                int(bool(worktree.get("dirty", False))),
                str(worktree.get("git_common_dir") or ""),
                stable_json(redact_mapping(worktree)),
            ),
        )

    def _upsert_remote(self, conn: sqlite3.Connection, repo_id: str, remote: dict[str, Any]) -> None:
        remote_id = str(
            remote.get("remote_id")
            or deterministic_id(
                "remote",
                {"repo_id": repo_id, "name": remote.get("name", ""), "canonical": remote.get("canonical_url", "")},
            )
        )
        conn.execute(
            """
            INSERT INTO repository_remotes (
                remote_id, repo_id, name, url_redacted, host, owner, repo, canonical_url, visibility, metadata, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(repo_id, name, canonical_url) DO UPDATE SET
                url_redacted = excluded.url_redacted,
                host = excluded.host,
                owner = excluded.owner,
                repo = excluded.repo,
                visibility = excluded.visibility,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            """,
            (
                remote_id,
                repo_id,
                str(remote.get("name") or "")[:120],
                str(remote.get("url_redacted") or "")[:1000],
                str(remote.get("host") or "")[:160],
                str(remote.get("owner") or "")[:160],
                str(remote.get("repo") or "")[:160],
                str(remote.get("canonical_url") or "")[:1000],
                str(remote.get("visibility") or "unknown")[:80],
                stable_json(redact_mapping(remote)),
            ),
        )

    def _repository_from_row(self, row: sqlite3.Row, *, with_children: bool) -> dict[str, Any]:
        payload = dict(row)
        payload["metadata"] = json.loads(str(row["metadata"]))
        payload["candidate_score"] = json.loads(str(row["candidate_score"]))
        payload["ignored"] = bool(row["ignored"])
        if with_children:
            payload["worktrees"] = []
            payload["remotes"] = []
        return payload

    def _worktree_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        payload["metadata"] = json.loads(str(row["metadata"]))
        payload["dirty"] = bool(row["dirty"])
        return payload

    def _remote_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        payload["metadata"] = json.loads(str(row["metadata"]))
        return payload

    def _source_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        payload["tags"] = json.loads(str(row["tags"]))
        payload["permissions"] = json.loads(str(row["permissions"]))
        payload["provenance"] = json.loads(str(row["provenance"]))
        payload["enabled"] = bool(row["enabled"])
        return payload

    def _recipe_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        payload["parsed"] = json.loads(str(row["parsed"]))
        return payload

    def _scan_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        payload["payload"] = json.loads(str(row["payload"]))
        return payload


def _dict_payload(value: Any) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}
