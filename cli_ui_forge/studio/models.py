from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

SourceType = Literal[
    "remote_git",
    "local_git",
    "local_folder",
    "archive",
    "executable",
    "python_script",
    "node_script",
    "shell_script",
    "installed_command",
    "install_command",
    "api_url",
    "openapi_file",
    "local_web_app",
    "unsupported",
]

IsolationLevel = Literal["strong", "container", "process", "none"]


@dataclass
class IntakePlan:
    source_type: SourceType
    original_source: str
    normalized_source: str
    source_fingerprint: str
    trust_status: str
    warnings: list[str] = field(default_factory=list)
    approvals_required: list[str] = field(default_factory=list)
    parsed_command: dict[str, Any] = field(default_factory=dict)
    license_status: str = "unknown"
    commit_sha: str = ""
    imported_file_count: int = 0
    language_summary: dict[str, int] = field(default_factory=dict)
    detected_secrets_status: str = "not_scanned"
    sandbox_location: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CapabilityArgument:
    name: str
    kind: str = "text"
    required: bool = False
    flags: list[str] = field(default_factory=list)
    choices: list[str] = field(default_factory=list)
    default: str | int | float | bool | None = None
    description: str = ""
    positional: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CapabilityCommand:
    id: str
    name: str
    description: str = ""
    base_command: list[str] = field(default_factory=list)
    arguments: list[CapabilityArgument] = field(default_factory=list)
    long_running: bool = False
    destructive: bool = False
    safe_to_probe: bool = False

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["arguments"] = [item.to_dict() for item in self.arguments]
        return result


@dataclass
class AppCapabilitySchema:
    schema_version: str
    project_id: str
    commands: list[CapabilityCommand] = field(default_factory=list)
    subcommands: list[dict[str, Any]] = field(default_factory=list)
    file_inputs: list[dict[str, Any]] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    environment_variables: list[dict[str, Any]] = field(default_factory=list)
    services: list[dict[str, Any]] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    progress_patterns: list[str] = field(default_factory=list)
    error_patterns: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    platform_capability_manifest: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["commands"] = [item.to_dict() for item in self.commands]
        return result


@dataclass
class RepoXrayReport:
    project_id: str
    languages: dict[str, int] = field(default_factory=dict)
    frameworks: list[str] = field(default_factory=list)
    package_managers: list[str] = field(default_factory=list)
    entrypoints: list[dict[str, Any]] = field(default_factory=list)
    config_files: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    existing_ui: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    license_summary: str = "unknown"
    file_count: int = 0
    analysis_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BlueprintProposal:
    blueprint_id: str
    name: str
    description: str
    intended_user: str
    screen_map: list[str]
    navigation: list[str]
    main_workflows: list[str]
    commands_mapped: list[str]
    commands_not_yet_mapped: list[str]
    components: list[str]
    permissions: list[str]
    risks: list[str]
    packaging_estimate: str
    testing_plan: list[str]
    accessibility_plan: list[str]
    expected_build_complexity: str
    features_deferred: list[str]
    mock_preview: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BuildReport:
    project_id: str
    generated_files: list[str]
    isolation_level: IsolationLevel
    commands_executed: list[list[str]]
    tests: list[dict[str, Any]]
    security_findings: list[str]
    license_findings: list[str]
    approved_for_install: bool = False
    install_blockers: list[str] = field(default_factory=list)
    command_results: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StudioProject:
    project_id: str
    name: str
    intake: dict[str, Any]
    xray: dict[str, Any]
    capability_schema: dict[str, Any]
    blueprints: list[dict[str, Any]]
    selected_blueprint_id: str = ""
    generated_source_dir: str = ""
    build_report: dict[str, Any] = field(default_factory=dict)
    status: str = "analyzed"
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
