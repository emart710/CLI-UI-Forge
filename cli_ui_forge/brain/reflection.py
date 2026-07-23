from __future__ import annotations

from collections import defaultdict
from typing import Any

from .models import LessonCandidate, MemoryEpisode
from .poisoning import classify_candidate_trust
from .provenance import deterministic_id
from .repository import BrainRepository


class ReflectionService:
    def __init__(self, repository: BrainRepository) -> None:
        self.repository = repository

    def reflect(self, project_id: str = "cli-ui-forge") -> list[LessonCandidate]:
        episodes = [
            MemoryEpisode(**episode)
            for episode in self.repository.list_episodes(project_id=project_id, limit=500)
            if episode.get("outcome") in {"success", "failure"}
        ]
        candidates: list[LessonCandidate] = []
        candidates.extend(self._field_correction_candidates(episodes))
        candidates.extend(self._failure_candidates(episodes))
        stored: list[LessonCandidate] = []
        for candidate in candidates:
            stored.append(self.repository.create_candidate(candidate, project_id=project_id))
        return stored

    def _field_correction_candidates(self, episodes: list[MemoryEpisode]) -> list[LessonCandidate]:
        grouped: dict[tuple[str, str, str], list[MemoryEpisode]] = defaultdict(list)
        for episode in episodes:
            corrections = episode.analysis_schema.get("user_corrections", [])
            if not isinstance(corrections, list):
                continue
            for correction in corrections:
                if not isinstance(correction, dict):
                    continue
                field = str(correction.get("field", ""))
                from_kind = str(correction.get("from", ""))
                to_kind = str(correction.get("to", ""))
                if field and to_kind:
                    grouped[(episode.framework, field, f"{from_kind}->{to_kind}")].append(episode)
        result = []
        for (framework, field, change), matches in grouped.items():
            if len(matches) < 2:
                continue
            title = f"Prefer {change.split('->')[-1]} for {field} in {framework}"
            statement = f"When a {framework} field named `{field}` is repeatedly corrected as {change}, prefer the corrected widget in future schemas."
            result.append(
                self._candidate(
                    title,
                    statement,
                    "widget_rule",
                    {"framework": framework, "field": field},
                    matches,
                    [],
                    0.72,
                    {"kind": "widget_mapping", "field": field, "change": change},
                )
            )
        return result

    def _failure_candidates(self, episodes: list[MemoryEpisode]) -> list[LessonCandidate]:
        grouped: dict[tuple[str, str], list[MemoryEpisode]] = defaultdict(list)
        for episode in episodes:
            failures = episode.analysis_schema.get("failures", [])
            if not isinstance(failures, list):
                continue
            for failure in failures:
                if isinstance(failure, dict):
                    signature = str(failure.get("signature", ""))[:160]
                else:
                    signature = str(failure)[:160]
                if signature:
                    grouped[(episode.framework, signature)].append(episode)
        result = []
        for (framework, signature), matches in grouped.items():
            if len(matches) < 2:
                continue
            title = f"Diagnose recurring {framework} failure"
            statement = f"The error signature `{signature}` recurs for {framework} wrappers and should be surfaced in failure diagnosis."
            result.append(
                self._candidate(
                    title,
                    statement,
                    "failure_diagnosis",
                    {"framework": framework, "error_signature": signature},
                    matches,
                    [],
                    0.68,
                    {"kind": "failure_diagnosis", "signature": signature},
                )
            )
        return result

    def _candidate(
        self,
        title: str,
        statement: str,
        candidate_type: str,
        scope: dict[str, str],
        supporting: list[MemoryEpisode],
        contradicting: list[MemoryEpisode],
        confidence: float,
        proposed_change: dict[str, Any],
    ) -> LessonCandidate:
        status, risks = classify_candidate_trust("deterministically_observed", len(supporting), bool(contradicting))
        candidate_id = deterministic_id(
            "candidate",
            {
                "title": title,
                "scope": scope,
                "supporting": [episode.episode_id for episode in supporting],
                "proposed_change": proposed_change,
            },
        )
        return LessonCandidate(
            candidate_id=candidate_id,
            title=title,
            statement=statement,
            candidate_type=candidate_type,
            scope=scope,
            supporting_episode_ids=[episode.episode_id for episode in supporting],
            contradicting_episode_ids=[episode.episode_id for episode in contradicting],
            confidence=confidence,
            proposed_change=proposed_change,
            evidence=[
                {
                    "episode_id": episode.episode_id,
                    "application_id": episode.application_id,
                    "outcome": episode.outcome,
                    "trust_level": "deterministically_observed",
                }
                for episode in supporting
            ],
            risks=risks,
            required_evaluations=["deterministic_regression", "security_regression"],
            status=status,  # type: ignore[arg-type]
        )
