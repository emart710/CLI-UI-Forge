from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

AssistantMode = Literal[
    "forge_guide",
    "analyzed_application",
    "form_assistant",
    "error_explainer",
    "documentation_assistant",
]
ExplanationLevel = Literal["beginner", "standard", "technical"]
ResponseSource = Literal["ollama", "deterministic_fallback"]
Confidence = Literal["high", "medium", "low"]

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5-coder:1.5b"
DEFAULT_PROJECT_ID = "cli-ui-forge"


@dataclass
class EvidenceReference:
    source_type: str
    label: str
    detail: str = ""
    line_start: int | None = None
    excerpt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "EvidenceReference":
        line_start = value.get("line_start")
        return cls(
            source_type=str(value.get("source_type", "local_evidence"))[:80],
            label=str(value.get("label", "Local evidence"))[:160],
            detail=str(value.get("detail", ""))[:500],
            line_start=int(line_start) if isinstance(line_start, (int, float)) else None,
            excerpt=str(value.get("excerpt", ""))[:500],
        )


@dataclass
class GuideResponse:
    answer: str
    response_source: ResponseSource
    confidence: Confidence
    evidence: list[EvidenceReference] = field(default_factory=list)
    inferred_statements: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "response_source": self.response_source,
            "confidence": self.confidence,
            "evidence": [item.to_dict() for item in self.evidence],
            "inferred_statements": self.inferred_statements,
            "warnings": self.warnings,
        }


@dataclass
class ExecutionResult:
    command: list[str] = field(default_factory=list)
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float | None = None
    working_directory: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ExecutionResult":
        command_value = value.get("command", [])
        command = [str(item) for item in command_value] if isinstance(command_value, list) else []
        exit_code_value = value.get("exit_code")
        duration_value = value.get("duration_seconds")
        return cls(
            command=command[:100],
            exit_code=int(exit_code_value) if isinstance(exit_code_value, (int, float)) else None,
            stdout=str(value.get("stdout", "")),
            stderr=str(value.get("stderr", "")),
            duration_seconds=float(duration_value) if isinstance(duration_value, (int, float)) else None,
            working_directory=str(value.get("working_directory")) if value.get("working_directory") else None,
        )


@dataclass
class ContextLimits:
    max_help_chars: int = 12000
    max_documentation_chars: int = 12000
    max_output_chars: int = 8000
    max_context_chars: int = 32000
    max_response_chars: int = 6000
    max_response_tokens: int = 900
    request_timeout: int = 45

    @classmethod
    def from_settings(cls, settings: "AISettings") -> "ContextLimits":
        return cls(
            max_response_chars=settings.max_response_chars,
            max_response_tokens=settings.max_response_tokens,
            request_timeout=settings.request_timeout,
        )


@dataclass
class AISettings:
    enable_local_ai: bool = True
    ollama_base_url: str = DEFAULT_BASE_URL
    selected_model: str = DEFAULT_MODEL
    request_timeout: int = 45
    max_response_chars: int = 6000
    max_response_tokens: int = 900
    explanation_level: ExplanationLevel = "standard"
    save_assistant_history: bool = False
    include_command_output: bool = False
    include_readme_files: bool = True
    include_schema_evidence: bool = True
    enable_generated_app_assistant: bool = True
    prefer_deterministic_simple: bool = True
    allow_external_ollama_url: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "AISettings":
        if not value:
            return cls()
        result = cls()
        result.enable_local_ai = _bool(value.get("enable_local_ai"), result.enable_local_ai)
        result.ollama_base_url = _string(value.get("ollama_base_url"), result.ollama_base_url, 500)
        result.selected_model = _string(value.get("selected_model"), result.selected_model, 120)
        result.request_timeout = _bounded_int(value.get("request_timeout"), result.request_timeout, 1, 300)
        result.max_response_chars = _bounded_int(value.get("max_response_chars"), result.max_response_chars, 500, 20000)
        result.max_response_tokens = _bounded_int(
            value.get("max_response_tokens"), result.max_response_tokens, 64, 4096
        )
        level = _string(value.get("explanation_level"), result.explanation_level, 30).lower()
        if level in {"beginner", "standard", "technical"}:
            result.explanation_level = level  # type: ignore[assignment]
        result.save_assistant_history = _bool(value.get("save_assistant_history"), result.save_assistant_history)
        result.include_command_output = _bool(value.get("include_command_output"), result.include_command_output)
        result.include_readme_files = _bool(value.get("include_readme_files"), result.include_readme_files)
        result.include_schema_evidence = _bool(value.get("include_schema_evidence"), result.include_schema_evidence)
        result.enable_generated_app_assistant = _bool(
            value.get("enable_generated_app_assistant"),
            result.enable_generated_app_assistant,
        )
        result.prefer_deterministic_simple = _bool(
            value.get("prefer_deterministic_simple"),
            result.prefer_deterministic_simple,
        )
        result.allow_external_ollama_url = _bool(
            value.get("allow_external_ollama_url"),
            result.allow_external_ollama_url,
        )
        return result


@dataclass
class GuideRequest:
    question: str
    mode: AssistantMode = "forge_guide"
    explanation_level: ExplanationLevel = "standard"
    project_id: str = DEFAULT_PROJECT_ID
    analysis_id: str | None = None
    model: str | None = None
    current_form_values: dict[str, str] = field(default_factory=dict)
    command_preview: list[str] = field(default_factory=list)
    execution_result: ExecutionResult | None = None
    request_id: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any], settings: AISettings) -> "GuideRequest":
        question = _string(payload.get("question"), "", 4000).strip()
        if not question:
            raise ValueError("Question is required.")
        mode = _string(payload.get("mode"), "forge_guide", 60)
        if mode not in {
            "forge_guide",
            "analyzed_application",
            "form_assistant",
            "error_explainer",
            "documentation_assistant",
        }:
            mode = "forge_guide"
        level = _string(payload.get("explanation_level"), settings.explanation_level, 40).lower()
        if level not in {"beginner", "standard", "technical"}:
            level = settings.explanation_level
        form_values = payload.get("current_form_values", {})
        if isinstance(form_values, dict):
            cleaned_form = {str(key)[:120]: str(value)[:1000] for key, value in form_values.items()}
        else:
            cleaned_form = {}
        preview_value = payload.get("command_preview", [])
        if isinstance(preview_value, list):
            command_preview = [str(item)[:1000] for item in preview_value[:100]]
        elif isinstance(preview_value, str):
            command_preview = [preview_value[:4000]]
        else:
            command_preview = []
        execution = payload.get("execution_result")
        return cls(
            question=question,
            mode=mode,  # type: ignore[arg-type]
            explanation_level=level,  # type: ignore[arg-type]
            project_id=_string(payload.get("project_id"), DEFAULT_PROJECT_ID, 160) or DEFAULT_PROJECT_ID,
            analysis_id=_optional_string(payload.get("analysis_id"), 160),
            model=_optional_string(payload.get("model"), 120),
            current_form_values=cleaned_form,
            command_preview=command_preview,
            execution_result=ExecutionResult.from_dict(execution) if isinstance(execution, dict) else None,
            request_id=_string(payload.get("request_id"), "", 120),
        )


@dataclass
class ContextSection:
    title: str
    source_type: str
    content: str
    evidence: EvidenceReference
    untrusted: bool = True


@dataclass
class GuideContext:
    question: str
    mode: AssistantMode
    explanation_level: ExplanationLevel
    sections: list[ContextSection] = field(default_factory=list)
    evidence: list[EvidenceReference] = field(default_factory=list)
    allowed_flags: set[str] = field(default_factory=set)

    def add_section(self, section: ContextSection) -> None:
        self.sections.append(section)
        self.evidence.append(section.evidence)


@dataclass
class OllamaStatus:
    executable_exists: bool
    service_reachable: bool
    installed_models: list[str]
    configured_model: str
    configured_model_available: bool
    base_url: str
    endpoint_allowed: bool
    available_memory_mb: int | None = None
    error: str = ""
    setup_hint: str = "CLI UI Forge still works without the AI guide. Install the optional model to receive natural-language explanations."

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return default


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _string(value: Any, default: str, limit: int) -> str:
    if value is None:
        return default
    return str(value)[:limit]


def _optional_string(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()[:limit]
    return text or None
