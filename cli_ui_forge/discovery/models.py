from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class RemoteIdentity:
    raw_url: str
    url_redacted: str
    host: str = ""
    owner: str = ""
    repo: str = ""
    canonical_url: str = ""
    visibility: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorktreeInfo:
    path: str
    branch: str = ""
    head: str = ""
    dirty: bool = False
    git_common_dir: str = ""
    role: str = "worktree"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CandidateScore:
    label: str
    score: int
    dimensions: dict[str, int]
    why: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RepositoryRecord:
    repo_id: str
    display_name: str
    fingerprint: str
    primary_path: str
    git_common_dir: str = ""
    remote_identity: str = ""
    visibility: str = "unknown"
    status: str = "new"
    metadata: dict[str, Any] = field(default_factory=dict)
    candidate_score: dict[str, Any] = field(default_factory=dict)
    worktrees: list[dict[str, Any]] = field(default_factory=list)
    remotes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanSummary:
    scan_id: str
    status: str
    roots: list[str]
    folders_scanned: int = 0
    repositories_found: int = 0
    repositories_skipped: int = 0
    worktrees_detected: int = 0
    repositories_deduplicated: int = 0
    ignored_repositories: int = 0
    permission_errors: list[str] = field(default_factory=list)
    excluded_folders: list[str] = field(default_factory=list)
    current_path: str = ""
    elapsed_seconds: float = 0.0
    repositories: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IntelligencePacket:
    schema_version: str
    repository_id: str
    local_evidence: dict[str, Any] = field(default_factory=dict)
    remote_evidence: dict[str, Any] = field(default_factory=dict)
    similar_projects: list[dict[str, Any]] = field(default_factory=list)
    existing_ui_forks: list[dict[str, Any]] = field(default_factory=list)
    license: dict[str, Any] = field(default_factory=dict)
    dependencies: dict[str, Any] = field(default_factory=dict)
    security: dict[str, Any] = field(default_factory=dict)
    recommended_patterns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    retrieved_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SkillSourceRecord:
    source_id: str
    name: str
    source_type: str
    locator: str
    description: str = ""
    purpose: str = ""
    tags: list[str] = field(default_factory=list)
    enabled: bool = False
    trust_level: str = "untrusted"
    state: str = "added"
    permissions: list[dict[str, Any]] = field(default_factory=list)
    update_policy: str = "notify_only"
    pinned_version: str = ""
    pinned_commit: str = ""
    checksum: str = ""
    detected_license: str = "unknown"
    provenance: dict[str, Any] = field(default_factory=dict)
    last_inspected: str = ""
    last_updated: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TerminalRecipeRecord:
    recipe_id: str
    command_text: str
    parsed: dict[str, Any]
    state: str = "added"
    risk_level: str = "review"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
