from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from .migrations import SCHEMA_VERSION, run_migrations
from .models import (
    BrainStatus,
    EvaluationResult,
    FeedbackRecord,
    LessonCandidate,
    MemoryEpisode,
    MemoryEvent,
    SearchResult,
)
from .poisoning import contains_secret, normalize_payload
from .provenance import content_hash, deterministic_id, random_id, stable_json


class BrainRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            run_migrations(conn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def status(self) -> BrainStatus:
        with self._connect() as conn:
            run_migrations(conn)
            integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
            fts5 = self._meta(conn, "memory_fts5_available") == "yes"
            return BrainStatus(
                schema_version=int(self._meta(conn, "memory_schema_version") or SCHEMA_VERSION),
                events=self._count(conn, "memory_events"),
                episodes=self._count(conn, "memory_episodes"),
                confirmed_successes=self._count_where(
                    conn, "memory_episodes", "confirmation_status = 'confirmed' AND outcome = 'success'"
                ),
                failures=self._count_where(conn, "memory_episodes", "outcome = 'failure'"),
                active_semantic_memories=self._count_where(conn, "memory_facts", "status = 'active'"),
                candidate_lessons=self._count_where(conn, "memory_candidates", "status IN ('candidate', 'testing')"),
                active_skills=self._count_where(conn, "memory_skill_versions", "enabled = 1"),
                quarantined_items=self._quarantined_count(conn),
                fts5_available=fts5,
                sqlite_vec_available=self._sqlite_vec_available(conn),
                embedding_backend="disabled",
                memory_size_bytes=self.path.stat().st_size if self.path.exists() else 0,
                snapshot_count=self._count(conn, "memory_snapshots"),
                last_snapshot=self._latest(conn, "memory_snapshots"),
                pending_migrations=max(0, SCHEMA_VERSION - int(self._meta(conn, "memory_schema_version") or 0)),
                last_successful_evaluation=self._latest_successful_evaluation(conn),
                database_integrity=integrity,
            )

    def append_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        project_id: str = "cli-ui-forge",
        application_id: str = "",
        episode_id: str = "",
        trust_level: str = "deterministically_observed",
        provenance: dict[str, Any] | None = None,
        event_id: str | None = None,
    ) -> MemoryEvent:
        normalized = normalize_payload(payload)
        event_hash = content_hash(
            {
                "project_id": project_id,
                "application_id": application_id,
                "episode_id": episode_id,
                "event_type": event_type,
                "payload": normalized,
                "provenance": provenance or {},
            }
        )
        event_id = event_id or deterministic_id("event", event_hash)
        with self._connect() as conn:
            run_migrations(conn)
            existing = conn.execute("SELECT * FROM memory_events WHERE source_hash = ?", (event_hash,)).fetchone()
            if existing:
                return self._event_from_row(existing)
            conn.execute(
                """
                INSERT INTO memory_events (
                    event_id, project_id, application_id, episode_id, event_type, trust_level,
                    payload, provenance, source_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    project_id[:160],
                    application_id[:160],
                    episode_id[:160],
                    event_type[:120],
                    trust_level,
                    stable_json(normalized),
                    stable_json(provenance or {}),
                    event_hash,
                ),
            )
            self._index(conn, event_id, "event", project_id, trust_level, event_type, stable_json(normalized))
            conn.commit()
            row = conn.execute("SELECT * FROM memory_events WHERE event_id = ?", (event_id,)).fetchone()
            return self._event_from_row(row)

    def list_events(self, project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_events WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM memory_events ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._event_from_row(row).to_dict() for row in rows]

    def upsert_episode(
        self,
        project_id: str,
        application_id: str,
        source_fingerprint: str,
        *,
        framework: str = "unknown",
        language: str = "unknown",
        analysis_schema: dict[str, Any] | None = None,
        help_evidence: str = "",
        generator_config: dict[str, Any] | None = None,
        outcome: str = "pending",
        confirmation_status: str = "unconfirmed",
        summary: str = "",
        skill_versions: list[str] | None = None,
        evaluation_scores: dict[str, float] | None = None,
    ) -> MemoryEpisode:
        episode_id = deterministic_id(
            "episode",
            {
                "project_id": project_id,
                "application_id": application_id,
                "source_fingerprint": source_fingerprint,
            },
        )
        schema = normalize_payload(analysis_schema or {})
        with self._connect() as conn:
            run_migrations(conn)
            conn.execute(
                """
                INSERT INTO memory_episodes (
                    episode_id, project_id, application_id, source_fingerprint, framework, language,
                    analysis_schema, help_evidence, generator_config, confirmation_status, skill_versions,
                    evaluation_scores, outcome, summary
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, application_id, source_fingerprint) DO UPDATE SET
                    framework = excluded.framework,
                    language = excluded.language,
                    analysis_schema = excluded.analysis_schema,
                    help_evidence = excluded.help_evidence,
                    generator_config = excluded.generator_config,
                    confirmation_status = excluded.confirmation_status,
                    skill_versions = excluded.skill_versions,
                    evaluation_scores = excluded.evaluation_scores,
                    outcome = excluded.outcome,
                    summary = excluded.summary,
                    updated_at = datetime('now')
                """,
                (
                    episode_id,
                    project_id[:160],
                    application_id[:160],
                    source_fingerprint,
                    framework[:80],
                    language[:80],
                    stable_json(schema),
                    help_evidence[:12000],
                    stable_json(generator_config or {}),
                    confirmation_status[:80],
                    stable_json(skill_versions or []),
                    stable_json(evaluation_scores or {}),
                    outcome[:80],
                    summary[:1000],
                ),
            )
            self._index(
                conn,
                episode_id,
                "episode",
                project_id,
                "deterministically_observed",
                application_id,
                f"{framework} {language} {summary} {stable_json(schema)} {help_evidence[:3000]}",
            )
            conn.commit()
            row = conn.execute("SELECT * FROM memory_episodes WHERE episode_id = ?", (episode_id,)).fetchone()
        self.append_event(
            "episode_upserted",
            {"episode_id": episode_id, "application_id": application_id, "outcome": outcome},
            project_id=project_id,
            application_id=application_id,
            episode_id=episode_id,
            trust_level="deterministically_observed",
        )
        return self._episode_from_row(row)

    def list_episodes(self, project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_episodes WHERE project_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_episodes ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self._episode_from_row(row).to_dict() for row in rows]

    def list_facts(self, project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_facts WHERE project_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM memory_facts ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
            facts = [self._fact_from_row(conn, row) for row in rows]
        return facts

    def list_feedback(self, project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_feedback WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_feedback ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self._feedback_from_row(row).to_dict() for row in rows]

    def add_feedback(
        self,
        feedback_type: str,
        target_type: str,
        target_id: str,
        rating: str,
        payload: dict[str, Any] | None = None,
        *,
        project_id: str = "cli-ui-forge",
    ) -> FeedbackRecord:
        normalized = normalize_payload(payload or {})
        feedback_id = deterministic_id(
            "feedback",
            {
                "project_id": project_id,
                "feedback_type": feedback_type,
                "target_type": target_type,
                "target_id": target_id,
                "rating": rating,
                "payload": normalized,
            },
        )
        with self._connect() as conn:
            run_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO memory_feedback (
                    feedback_id, project_id, target_type, target_id, feedback_type, rating, payload, trust_level
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'user_confirmed')
                """,
                (
                    feedback_id,
                    project_id[:160],
                    target_type[:80],
                    target_id[:160],
                    feedback_type[:120],
                    rating[:80],
                    stable_json(normalized),
                ),
            )
            self._index(
                conn, feedback_id, "feedback", project_id, "user_confirmed", feedback_type, stable_json(normalized)
            )
            conn.commit()
            row = conn.execute("SELECT * FROM memory_feedback WHERE feedback_id = ?", (feedback_id,)).fetchone()
        self.append_event(
            "feedback_recorded",
            {"feedback_id": feedback_id, "feedback_type": feedback_type, "target_id": target_id, "rating": rating},
            project_id=project_id,
            trust_level="user_confirmed",
        )
        return FeedbackRecord(
            **self._feedback_from_row(row).to_dict(),
        )

    def remove_feedback(self, feedback_id: str, *, project_id: str = "cli-ui-forge") -> None:
        with self._connect() as conn:
            run_migrations(conn)
            row = conn.execute(
                "SELECT project_id FROM memory_feedback WHERE feedback_id = ?",
                (feedback_id,),
            ).fetchone()
            if not row:
                raise ValueError("Feedback not found.")
            if str(row["project_id"]) != project_id:
                raise ValueError("Feedback belongs to a different project.")
            conn.execute("DELETE FROM memory_feedback WHERE feedback_id = ?", (feedback_id,))
            try:
                conn.execute(
                    "DELETE FROM memory_search_fts WHERE item_id = ? AND item_type = 'feedback'", (feedback_id,)
                )
            except sqlite3.OperationalError:
                pass
            conn.commit()
        self.append_event(
            "feedback_removed",
            {"feedback_id": feedback_id},
            project_id=project_id,
            trust_level="user_confirmed",
        )

    def create_candidate(self, candidate: LessonCandidate, *, project_id: str = "cli-ui-forge") -> LessonCandidate:
        normalized_evidence = normalize_payload({"evidence": candidate.evidence})["evidence"]
        with self._connect() as conn:
            run_migrations(conn)
            conn.execute(
                """
                INSERT INTO memory_candidates (
                    candidate_id, project_id, candidate_type, title, statement, scope, proposed_change, evidence,
                    risks, required_evaluations, supporting_episode_ids, contradicting_episode_ids, confidence, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    title = excluded.title,
                    statement = excluded.statement,
                    scope = excluded.scope,
                    proposed_change = excluded.proposed_change,
                    evidence = excluded.evidence,
                    risks = excluded.risks,
                    required_evaluations = excluded.required_evaluations,
                    supporting_episode_ids = excluded.supporting_episode_ids,
                    contradicting_episode_ids = excluded.contradicting_episode_ids,
                    confidence = excluded.confidence,
                    status = excluded.status,
                    updated_at = datetime('now')
                """,
                (
                    candidate.candidate_id,
                    project_id[:160],
                    candidate.candidate_type[:120],
                    candidate.title[:180],
                    candidate.statement[:2000],
                    stable_json(candidate.scope),
                    stable_json(candidate.proposed_change),
                    stable_json(normalized_evidence),
                    stable_json(candidate.risks),
                    stable_json(candidate.required_evaluations),
                    stable_json(candidate.supporting_episode_ids),
                    stable_json(candidate.contradicting_episode_ids),
                    max(0.0, min(1.0, candidate.confidence)),
                    candidate.status,
                ),
            )
            for episode_id in candidate.supporting_episode_ids:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO memory_candidate_evidence (candidate_id, episode_id, evidence_role)
                    SELECT ?, ?, 'support'
                    WHERE EXISTS (SELECT 1 FROM memory_episodes WHERE episode_id = ?)
                    """,
                    (candidate.candidate_id, episode_id, episode_id),
                )
            for episode_id in candidate.contradicting_episode_ids:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO memory_candidate_evidence (candidate_id, episode_id, evidence_role)
                    SELECT ?, ?, 'counterexample'
                    WHERE EXISTS (SELECT 1 FROM memory_episodes WHERE episode_id = ?)
                    """,
                    (candidate.candidate_id, episode_id, episode_id),
                )
            self._index(
                conn,
                candidate.candidate_id,
                "candidate",
                project_id,
                "deterministically_observed",
                candidate.title,
                candidate.statement + " " + stable_json(candidate.scope),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM memory_candidates WHERE candidate_id = ?", (candidate.candidate_id,)
            ).fetchone()
        self.append_event(
            "skill_candidate_proposed" if candidate.candidate_type == "skill" else "lesson_candidate_proposed",
            {"candidate_id": candidate.candidate_id, "title": candidate.title, "status": candidate.status},
            project_id=project_id,
            trust_level="deterministically_observed",
        )
        return self._candidate_from_row(row)

    def list_candidates(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_candidates WHERE project_id = ? ORDER BY updated_at DESC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM memory_candidates ORDER BY updated_at DESC").fetchall()
        return [self._candidate_from_row(row).to_dict() for row in rows]

    def evaluate_candidate(self, candidate_id: str, dataset_version: str = "local-v1") -> EvaluationResult:
        with self._connect() as conn:
            run_migrations(conn)
            row = conn.execute("SELECT * FROM memory_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if not row:
                raise ValueError("Candidate not found.")
            candidate = self._candidate_from_row(row)
            failures = []
            if candidate.contradicting_episode_ids:
                failures.append("Candidate has counterexamples.")
            if any("secret" in risk.lower() for risk in candidate.risks):
                failures.append("Candidate risk mentions secret leakage.")
            if candidate.confidence < 0.55:
                failures.append("Candidate confidence is below the evaluation threshold.")
            metrics = {
                "supporting_examples": float(len(candidate.supporting_episode_ids)),
                "counterexamples": float(len(candidate.contradicting_episode_ids)),
                "confidence": candidate.confidence,
                "security_regressions": 1.0 if failures else 0.0,
            }
            passed = not failures and len(candidate.supporting_episode_ids) >= 1
            evaluation_id = deterministic_id(
                "eval", {"candidate_id": candidate_id, "dataset_version": dataset_version, "metrics": metrics}
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO memory_evaluations (
                    evaluation_id, candidate_id, project_id, dataset_version, baseline_result, candidate_result,
                    metric_values, failures, reproducibility, passed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evaluation_id,
                    candidate_id,
                    str(row["project_id"]),
                    dataset_version[:120],
                    stable_json({"configuration": "current-baseline"}),
                    stable_json({"configuration": "candidate", "candidate_id": candidate_id}),
                    stable_json(metrics),
                    stable_json(failures),
                    stable_json({"schema_version": SCHEMA_VERSION, "deterministic": True}),
                    1 if passed else 0,
                ),
            )
            conn.commit()
            eval_row = conn.execute(
                "SELECT * FROM memory_evaluations WHERE evaluation_id = ?", (evaluation_id,)
            ).fetchone()
        self.append_event(
            "candidate_evaluated",
            {"candidate_id": candidate_id, "evaluation_id": evaluation_id, "passed": passed},
            project_id=str(row["project_id"]),
            trust_level="test_verified",
        )
        return self._evaluation_from_row(eval_row)

    def set_candidate_status(self, candidate_id: str, status: str, *, project_id: str = "cli-ui-forge") -> None:
        if status not in {
            "approved",
            "rejected",
            "quarantined",
            "revision_requested",
            "more_evidence_requested",
            "active",
        }:
            raise ValueError("Unsupported candidate status.")
        with self._connect() as conn:
            run_migrations(conn)
            row = conn.execute("SELECT * FROM memory_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if not row:
                raise ValueError("Candidate not found.")
            if status in {"approved", "active"}:
                passed = conn.execute(
                    "SELECT COUNT(*) FROM memory_evaluations WHERE candidate_id = ? AND passed = 1",
                    (candidate_id,),
                ).fetchone()[0]
                if not passed:
                    raise ValueError("Candidate approval requires a passing evaluation.")
            conn.execute(
                "UPDATE memory_candidates SET status = ?, updated_at = datetime('now') WHERE candidate_id = ?",
                (status, candidate_id),
            )
            conn.commit()
        self.append_event(
            f"candidate_{status}",
            {"candidate_id": candidate_id, "status": status},
            project_id=project_id,
            trust_level="user_confirmed" if status in {"approved", "rejected"} else "deterministically_observed",
        )

    def promote_candidate_to_fact(self, candidate_id: str, *, explicit_user_approval: bool = False) -> str:
        with self._connect() as conn:
            run_migrations(conn)
            row = conn.execute("SELECT * FROM memory_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if not row:
                raise ValueError("Candidate not found.")
            candidate = self._candidate_from_row(row)
            passed = conn.execute(
                "SELECT COUNT(*) FROM memory_evaluations WHERE candidate_id = ? AND passed = 1",
                (candidate_id,),
            ).fetchone()[0]
            if not passed:
                raise ValueError("Promotion requires a passing evaluation.")
            if len(candidate.supporting_episode_ids) < 2 and not explicit_user_approval:
                raise ValueError("Promotion requires repeated support or explicit user approval.")
            if contains_secret(candidate.to_dict()):
                raise ValueError("Secret-containing candidates cannot be promoted.")
            fact_id = deterministic_id("fact", {"candidate_id": candidate_id, "statement": candidate.statement})
            conn.execute(
                """
                INSERT OR REPLACE INTO memory_facts (
                    fact_id, project_id, statement, framework, language, confidence, applicability,
                    creation_method, last_evaluation, status, version, trust_level, provenance, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'candidate_promotion', ?, 'active', '0.1.0', 'user_confirmed', ?, datetime('now'))
                """,
                (
                    fact_id,
                    str(row["project_id"]),
                    candidate.statement,
                    candidate.scope.get("framework", ""),
                    candidate.scope.get("language", ""),
                    candidate.confidence,
                    stable_json(candidate.scope),
                    stable_json({"candidate_id": candidate_id}),
                    stable_json({"candidate_id": candidate_id, "approval": explicit_user_approval}),
                ),
            )
            for episode_id in candidate.supporting_episode_ids:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO memory_fact_evidence (fact_id, episode_id, evidence_role)
                    VALUES (?, ?, 'support')
                    """,
                    (fact_id, episode_id),
                )
            conn.execute(
                "UPDATE memory_candidates SET status = 'active', updated_at = datetime('now') WHERE candidate_id = ?",
                (candidate_id,),
            )
            self._index(
                conn,
                fact_id,
                "semantic_memory",
                str(row["project_id"]),
                "user_confirmed",
                "Learned pattern",
                candidate.statement,
            )
            conn.commit()
        self.append_event(
            "semantic_memory_promoted",
            {"candidate_id": candidate_id, "fact_id": fact_id},
            project_id=str(row["project_id"]),
            trust_level="user_confirmed",
        )
        return fact_id

    def search(self, query: str, filters: dict[str, Any] | None = None, limit: int = 10) -> list[SearchResult]:
        filters = filters or {}
        project_id = str(filters.get("project_id") or "")
        trust_level = str(filters.get("trust_level") or "")
        limit = max(1, min(limit, 50))
        with self._connect() as conn:
            run_migrations(conn)
            fts5 = self._meta(conn, "memory_fts5_available") == "yes"
            params: list[Any] = []
            where = []
            if project_id:
                where.append("project_id = ?")
                params.append(project_id)
            if trust_level:
                where.append("trust_level = ?")
                params.append(trust_level)
            if fts5 and query.strip():
                where.append("memory_search_fts MATCH ?")
                params.append(_fts_query(query))
                sql = (
                    "SELECT item_id, item_type, project_id, trust_level, title, body, bm25(memory_search_fts) AS rank "
                    "FROM memory_search_fts"
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY rank LIMIT ?"
                rows = conn.execute(sql, [*params, limit]).fetchall()
                results = [
                    SearchResult(
                        item_id=str(row["item_id"]),
                        item_type=str(row["item_type"]),
                        title=str(row["title"]),
                        snippet=str(row["body"])[:500],
                        score=float(row["rank"]),
                        trust_level=str(row["trust_level"]),
                        project_id=str(row["project_id"]),
                        provenance={"backend": "sqlite_fts5"},
                    )
                    for row in rows
                ]
            else:
                like = f"%{query.strip()}%"
                where.append("(title LIKE ? OR body LIKE ?)")
                params.extend([like, like])
                sql = "SELECT item_id, item_type, project_id, trust_level, title, body FROM memory_search_fts"
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY rowid DESC LIMIT ?"
                try:
                    rows = conn.execute(sql, [*params, limit]).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                results = [
                    SearchResult(
                        item_id=str(row["item_id"]),
                        item_type=str(row["item_type"]),
                        title=str(row["title"]),
                        snippet=str(row["body"])[:500],
                        score=0.0,
                        trust_level=str(row["trust_level"]),
                        project_id=str(row["project_id"]),
                        provenance={"backend": "sqlite_like"},
                    )
                    for row in rows
                ]
            self._record_retrieval(
                conn, project_id or "cli-ui-forge", query, filters, results, "sqlite_fts5" if fts5 else "sqlite_like"
            )
            conn.commit()
        return results

    def rebuild_fts(self, project_id: str | None = None) -> int:
        with self._connect() as conn:
            run_migrations(conn)
            if self._meta(conn, "memory_fts5_available") != "yes":
                raise ValueError("SQLite FTS5 is unavailable.")
            if project_id:
                conn.execute("DELETE FROM memory_search_fts WHERE project_id = ?", (project_id,))
            else:
                conn.execute("DELETE FROM memory_search_fts")
            indexed = 0
            indexed += self._reindex_table(
                conn,
                "memory_events",
                "event",
                "event_id",
                "event_type",
                "payload",
                project_id,
            )
            indexed += self._reindex_table(
                conn,
                "memory_episodes",
                "episode",
                "episode_id",
                "application_id",
                "analysis_schema || ' ' || help_evidence || ' ' || summary",
                project_id,
                trust_level="'deterministically_observed'",
            )
            indexed += self._reindex_table(
                conn,
                "memory_facts",
                "semantic_memory",
                "fact_id",
                "'Learned pattern'",
                "statement || ' ' || applicability",
                project_id,
            )
            indexed += self._reindex_table(
                conn,
                "memory_candidates",
                "candidate",
                "candidate_id",
                "title",
                "statement || ' ' || scope || ' ' || evidence",
                project_id,
                trust_level="'deterministically_observed'",
            )
            indexed += self._reindex_table(
                conn,
                "memory_feedback",
                "feedback",
                "feedback_id",
                "feedback_type",
                "rating || ' ' || payload",
                project_id,
                trust_level="'user_confirmed'",
            )
            conn.commit()
        self.append_event(
            "memory_fts_rebuilt",
            {"indexed_items": indexed},
            project_id=project_id or "cli-ui-forge",
            trust_level="test_verified",
        )
        return indexed

    def export_project(self, project_id: str | None = None) -> dict[str, Any]:
        project_id = project_id or ""
        with self._connect() as conn:
            run_migrations(conn)
            tables = [
                "memory_events",
                "memory_episodes",
                "memory_facts",
                "memory_fact_evidence",
                "memory_feedback",
                "memory_candidates",
                "memory_evaluations",
                "memory_skill_versions",
                "memory_skill_usage",
                "memory_tombstones",
            ]
            payload: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "project_id": project_id or "all",
                "tables": {},
            }
            for table in tables:
                if project_id and self._has_project_column(conn, table):
                    rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,)).fetchall()
                else:
                    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
                payload["tables"][table] = [dict(row) for row in rows]
        return payload

    def import_payload(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload.get("tables"), dict):
            raise ValueError("Brain import requires a tables object.")
        with self._connect() as conn:
            run_migrations(conn)
            self.create_snapshot("before_import")
            for table, rows in payload["tables"].items():
                if table not in {
                    "memory_events",
                    "memory_episodes",
                    "memory_facts",
                    "memory_feedback",
                    "memory_candidates",
                    "memory_evaluations",
                    "memory_skill_versions",
                    "memory_tombstones",
                }:
                    continue
                if not isinstance(rows, list):
                    continue
                columns = [str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    selected = {key: row[key] for key in columns if key in row}
                    if not selected:
                        continue
                    placeholders = ", ".join("?" for _ in selected)
                    names = ", ".join(selected)
                    conn.execute(
                        f"INSERT OR IGNORE INTO {table} ({names}) VALUES ({placeholders})",
                        list(selected.values()),
                    )
            conn.commit()

    def create_snapshot(self, reason: str = "manual", *, project_id: str = "cli-ui-forge") -> str:
        snapshot_dir = self.path.parent / "snapshots"
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        snapshot_id = random_id("snapshot")
        target = snapshot_dir / f"{snapshot_id}.sqlite3"
        if self.path.exists():
            shutil.copy2(self.path, target)
        else:
            target.write_bytes(b"")
        digest = content_hash({"path": str(target), "size": target.stat().st_size, "reason": reason})
        with self._connect() as conn:
            run_migrations(conn)
            conn.execute(
                """
                INSERT INTO memory_snapshots (
                    snapshot_id, project_id, path, schema_version, active_skill_versions, configuration, integrity_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, project_id, str(target), SCHEMA_VERSION, "[]", stable_json({"reason": reason}), digest),
            )
            conn.commit()
        return snapshot_id

    def list_snapshots(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._connect() as conn:
            run_migrations(conn)
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM memory_snapshots WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_snapshots ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    def restore_snapshot(self, snapshot_id: str) -> None:
        with self._connect() as conn:
            row = conn.execute("SELECT path FROM memory_snapshots WHERE snapshot_id = ?", (snapshot_id,)).fetchone()
        if not row:
            raise ValueError("Snapshot not found.")
        source = Path(str(row["path"]))
        if not source.is_file():
            raise ValueError("Snapshot file is missing.")
        shutil.copy2(source, self.path)
        with self._connect() as conn:
            run_migrations(conn)

    def tombstone(self, target_type: str, target_id: str, reason: str, *, project_id: str = "cli-ui-forge") -> str:
        tombstone_id = deterministic_id(
            "tombstone",
            {"project_id": project_id, "target_type": target_type, "target_id": target_id, "reason": reason},
        )
        with self._connect() as conn:
            run_migrations(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO memory_tombstones (tombstone_id, project_id, target_type, target_id, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (tombstone_id, project_id, target_type[:80], target_id[:160], reason[:500]),
            )
            conn.commit()
        self.append_event(
            "memory_tombstoned",
            {"target_type": target_type, "target_id": target_id, "reason": reason},
            project_id=project_id,
            trust_level="user_confirmed",
        )
        return tombstone_id

    def delete_project_memory(self, project_id: str) -> None:
        self.create_snapshot("before_delete_project", project_id=project_id)
        with self._connect() as conn:
            run_migrations(conn)
            for table in (
                "memory_retrieval_log",
                "memory_skill_usage",
                "memory_evaluations",
                "memory_feedback",
                "memory_candidates",
                "memory_facts",
                "memory_artifacts",
                "memory_episodes",
                "memory_events",
            ):
                if self._has_project_column(conn, table):
                    conn.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
            try:
                conn.execute("DELETE FROM memory_search_fts WHERE project_id = ?", (project_id,))
            except sqlite3.OperationalError:
                pass
            conn.commit()
        self.tombstone("project", project_id, "Project memory deleted", project_id=project_id)

    def delete_episode(self, episode_id: str, *, project_id: str = "cli-ui-forge") -> None:
        self.create_snapshot("before_delete_episode", project_id=project_id)
        with self._connect() as conn:
            run_migrations(conn)
            row = conn.execute(
                "SELECT project_id FROM memory_episodes WHERE episode_id = ?",
                (episode_id,),
            ).fetchone()
            if not row:
                raise ValueError("Episode not found.")
            if str(row["project_id"]) != project_id:
                raise ValueError("Episode belongs to a different project.")
            conn.execute("DELETE FROM memory_episodes WHERE episode_id = ?", (episode_id,))
            try:
                conn.execute("DELETE FROM memory_search_fts WHERE item_id = ? AND item_type = 'episode'", (episode_id,))
            except sqlite3.OperationalError:
                pass
            conn.commit()
        self.tombstone("episode", episode_id, "Episode memory deleted", project_id=project_id)

    def _index(
        self,
        conn: sqlite3.Connection,
        item_id: str,
        item_type: str,
        project_id: str,
        trust_level: str,
        title: str,
        body: str,
    ) -> None:
        try:
            conn.execute("DELETE FROM memory_search_fts WHERE item_id = ? AND item_type = ?", (item_id, item_type))
            conn.execute(
                """
                INSERT INTO memory_search_fts (item_id, item_type, project_id, trust_level, title, body)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (item_id, item_type, project_id, trust_level, title[:200], body[:12000]),
            )
        except sqlite3.OperationalError:
            return

    def _record_retrieval(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        query: str,
        filters: dict[str, Any],
        results: list[SearchResult],
        backend: str,
    ) -> None:
        retrieval_id = deterministic_id(
            "retrieval",
            {"project_id": project_id, "query": query, "filters": filters, "results": [r.item_id for r in results]},
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO memory_retrieval_log (retrieval_id, project_id, query, filters, result_ids, backend)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                retrieval_id,
                project_id,
                query[:1000],
                stable_json(filters),
                stable_json([result.item_id for result in results]),
                backend,
            ),
        )

    def _reindex_table(
        self,
        conn: sqlite3.Connection,
        table: str,
        item_type: str,
        id_expr: str,
        title_expr: str,
        body_expr: str,
        project_id: str | None,
        *,
        trust_level: str = "trust_level",
    ) -> int:
        where = ""
        params: list[Any] = []
        if project_id and self._has_project_column(conn, table):
            where = " WHERE project_id = ?"
            params.append(project_id)
        sql = (
            f"SELECT {id_expr} AS item_id, project_id, {trust_level} AS trust_level, "
            f"{title_expr} AS title, {body_expr} AS body FROM {table}{where}"
        )
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            self._index(
                conn,
                str(row["item_id"]),
                item_type,
                str(row["project_id"]),
                str(row["trust_level"]),
                str(row["title"]),
                str(row["body"]),
            )
        return len(rows)

    def _event_from_row(self, row: sqlite3.Row) -> MemoryEvent:
        return MemoryEvent(
            event_id=str(row["event_id"]),
            project_id=str(row["project_id"]),
            application_id=str(row["application_id"]),
            episode_id=str(row["episode_id"]),
            event_type=str(row["event_type"]),
            trust_level=str(row["trust_level"]),  # type: ignore[arg-type]
            payload=json.loads(str(row["payload"])),
            provenance=json.loads(str(row["provenance"])),
            source_hash=str(row["source_hash"]),
            created_at=str(row["created_at"]),
        )

    def _episode_from_row(self, row: sqlite3.Row) -> MemoryEpisode:
        return MemoryEpisode(
            episode_id=str(row["episode_id"]),
            project_id=str(row["project_id"]),
            application_id=str(row["application_id"]),
            source_fingerprint=str(row["source_fingerprint"]),
            framework=str(row["framework"]),
            language=str(row["language"]),
            outcome=str(row["outcome"]),
            confirmation_status=str(row["confirmation_status"]),
            summary=str(row["summary"]),
            analysis_schema=json.loads(str(row["analysis_schema"])),
            generator_config=json.loads(str(row["generator_config"])),
            skill_versions=json.loads(str(row["skill_versions"])),
            evaluation_scores=json.loads(str(row["evaluation_scores"])),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _candidate_from_row(self, row: sqlite3.Row) -> LessonCandidate:
        return LessonCandidate(
            candidate_id=str(row["candidate_id"]),
            title=str(row["title"]),
            statement=str(row["statement"]),
            candidate_type=str(row["candidate_type"]),
            scope=json.loads(str(row["scope"])),
            supporting_episode_ids=json.loads(str(row["supporting_episode_ids"])),
            contradicting_episode_ids=json.loads(str(row["contradicting_episode_ids"])),
            confidence=float(row["confidence"]),
            proposed_change=json.loads(str(row["proposed_change"])),
            evidence=json.loads(str(row["evidence"])),
            risks=json.loads(str(row["risks"])),
            required_evaluations=json.loads(str(row["required_evaluations"])),
            status=str(row["status"]),  # type: ignore[arg-type]
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _fact_from_row(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        fact_id = str(row["fact_id"])
        evidence = conn.execute(
            "SELECT episode_id, evidence_role, detail FROM memory_fact_evidence WHERE fact_id = ?",
            (fact_id,),
        ).fetchall()
        return {
            "fact_id": fact_id,
            "project_id": str(row["project_id"]),
            "statement": str(row["statement"]),
            "framework": str(row["framework"]),
            "language": str(row["language"]),
            "confidence": float(row["confidence"]),
            "applicability": json.loads(str(row["applicability"])),
            "creation_method": str(row["creation_method"]),
            "last_evaluation": json.loads(str(row["last_evaluation"])),
            "status": str(row["status"]),
            "version": str(row["version"]),
            "trust_level": str(row["trust_level"]),
            "provenance": json.loads(str(row["provenance"])),
            "supporting_episode_ids": [
                str(item["episode_id"]) for item in evidence if str(item["evidence_role"]) == "support"
            ],
            "counterexample_episode_ids": [
                str(item["episode_id"]) for item in evidence if str(item["evidence_role"]) == "counterexample"
            ],
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _feedback_from_row(self, row: sqlite3.Row) -> FeedbackRecord:
        return FeedbackRecord(
            feedback_id=str(row["feedback_id"]),
            project_id=str(row["project_id"]),
            feedback_type=str(row["feedback_type"]),
            target_type=str(row["target_type"]),
            target_id=str(row["target_id"]),
            rating=str(row["rating"]),
            payload=json.loads(str(row["payload"])),
            trust_level=str(row["trust_level"]),  # type: ignore[arg-type]
            created_at=str(row["created_at"]),
        )

    def _evaluation_from_row(self, row: sqlite3.Row) -> EvaluationResult:
        return EvaluationResult(
            evaluation_id=str(row["evaluation_id"]),
            candidate_id=str(row["candidate_id"]),
            dataset_version=str(row["dataset_version"]),
            baseline_result=json.loads(str(row["baseline_result"])),
            candidate_result=json.loads(str(row["candidate_result"])),
            metric_values=json.loads(str(row["metric_values"])),
            failures=json.loads(str(row["failures"])),
            reproducibility=json.loads(str(row["reproducibility"])),
            passed=bool(row["passed"]),
            created_at=str(row["created_at"]),
        )

    def _meta(self, conn: sqlite3.Connection, key: str) -> str:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else ""

    def _count(self, conn: sqlite3.Connection, table: str) -> int:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def _count_where(self, conn: sqlite3.Connection, table: str, where: str) -> int:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0])

    def _quarantined_count(self, conn: sqlite3.Connection) -> int:
        return sum(
            self._count_where(conn, table, "status = 'quarantined'")
            for table in ("memory_candidates", "memory_facts", "memory_skill_versions")
        )

    def _latest(self, conn: sqlite3.Connection, table: str) -> str:
        row = conn.execute(f"SELECT created_at FROM {table} ORDER BY created_at DESC LIMIT 1").fetchone()
        return str(row["created_at"]) if row else ""

    def _latest_successful_evaluation(self, conn: sqlite3.Connection) -> str:
        row = conn.execute(
            "SELECT created_at FROM memory_evaluations WHERE passed = 1 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        return str(row["created_at"]) if row else ""

    def _has_project_column(self, conn: sqlite3.Connection, table: str) -> bool:
        return any(str(row["name"]) == "project_id" for row in conn.execute(f"PRAGMA table_info({table})").fetchall())

    def _sqlite_vec_available(self, conn: sqlite3.Connection) -> bool:
        try:
            conn.execute("SELECT vec_version()")
        except sqlite3.Error:
            return False
        return True


def _fts_query(query: str) -> str:
    tokens = [token.replace('"', "") for token in query.split() if token.strip()]
    return " OR ".join(f'"{token}"' for token in tokens[:12]) or '""'
