from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

FieldKind = Literal["boolean", "text", "integer", "float", "choice", "path", "raw_args"]


@dataclass
class CliField:
    name: str
    flags: list[str] = field(default_factory=list)
    kind: FieldKind = "text"
    description: str = ""
    required: bool = False
    positional: bool = False
    choices: list[str] = field(default_factory=list)
    default: str | int | float | bool | None = None
    metavar: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Analysis:
    analysis_id: str
    requested_target: str
    display_name: str
    base_command: list[str]
    working_directory: str | None
    framework: str
    help_text: str
    fields: list[CliField]
    warnings: list[str] = field(default_factory=list)
    license_summary: str = "Unknown"
    ai_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["fields"] = [field.to_dict() for field in self.fields]
        return result
