from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

TrustLevel = Literal[
    "system_verified",
    "test_verified",
    "user_confirmed",
    "deterministically_observed",
    "model_inferred",
    "third_party_research",
    "untrusted_application_content",
    "quarantined",
    "rejected",
]

MemoryStatus = Literal["active", "candidate", "approved", "rejected", "quarantined", "deprecated"]
CandidateStatus = Literal[
    "candidate",
    "testing",
    "approved",
    "active",
    "rejected",
    "quarantined",
    "revision_requested",
    "more_evidence_requested",
]
SkillStatus = Literal[
    "built_in",
    "installed",
    "candidate",
    "testing",
    "approved",
    "active",
    "deprecated",
    "quarantined",
    "rejected",
]


@dataclass
class MemoryEvent:
    event_id: str
    event_type: str
    project_id: str = "cli-ui-forge"
    application_id: str = ""
    episode_id: str = ""
    trust_level: TrustLevel = "deterministically_observed"
    payload: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    source_hash: str = ""
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MemoryEpisode:
    episode_id: str
    project_id: str
    application_id: str
    source_fingerprint: str
    framework: str = "unknown"
    language: str = "unknown"
    outcome: str = "pending"
    confirmation_status: str = "unconfirmed"
    summary: str = ""
    analysis_schema: dict[str, Any] = field(default_factory=dict)
    generator_config: dict[str, Any] = field(default_factory=dict)
    skill_versions: list[str] = field(default_factory=list)
    evaluation_scores: dict[str, float] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SemanticMemory:
    fact_id: str
    statement: str
    project_id: str = "cli-ui-forge"
    framework: str = ""
    language: str = ""
    confidence: float = 0.0
    status: MemoryStatus = "candidate"
    version: str = "0.1.0"
    trust_level: TrustLevel = "deterministically_observed"
    applicability: dict[str, Any] = field(default_factory=dict)
    supporting_episode_ids: list[str] = field(default_factory=list)
    counterexample_episode_ids: list[str] = field(default_factory=list)
    provenance: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FeedbackRecord:
    feedback_id: str
    project_id: str
    feedback_type: str
    target_type: str
    target_id: str
    rating: str
    payload: dict[str, Any] = field(default_factory=dict)
    trust_level: TrustLevel = "user_confirmed"
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LessonCandidate:
    candidate_id: str
    title: str
    statement: str
    candidate_type: str
    scope: dict[str, str]
    supporting_episode_ids: list[str]
    contradicting_episode_ids: list[str]
    confidence: float
    proposed_change: dict[str, Any]
    evidence: list[dict[str, Any]]
    risks: list[str]
    required_evaluations: list[str]
    status: CandidateStatus = "candidate"
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvaluationResult:
    evaluation_id: str
    candidate_id: str
    dataset_version: str
    baseline_result: dict[str, Any]
    candidate_result: dict[str, Any]
    metric_values: dict[str, float]
    failures: list[str]
    reproducibility: dict[str, Any]
    passed: bool
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SearchResult:
    item_id: str
    item_type: str
    title: str
    snippet: str
    score: float
    trust_level: str
    project_id: str
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BrainStatus:
    schema_version: int
    events: int
    episodes: int
    confirmed_successes: int
    failures: int
    active_semantic_memories: int
    candidate_lessons: int
    active_skills: int
    quarantined_items: int
    fts5_available: bool
    sqlite_vec_available: bool
    embedding_backend: str
    memory_size_bytes: int
    snapshot_count: int
    last_snapshot: str
    pending_migrations: int
    last_successful_evaluation: str
    database_integrity: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
