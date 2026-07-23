from __future__ import annotations

from typing import Any

from cli_ui_forge.platforms import platform_manifest_for_schema, validate_platform_capability_manifest

from .models import AppCapabilitySchema, CapabilityArgument, CapabilityCommand

CAPABILITY_SCHEMA_VERSION = "1.0"
ARGUMENT_KINDS = {"text", "integer", "float", "boolean", "choice", "path", "file", "directory", "raw_args"}


def validate_capability_schema(schema: AppCapabilitySchema) -> AppCapabilitySchema:
    return validate_capability_schema_payload(schema.to_dict())


def validate_capability_schema_payload(payload: dict[str, Any]) -> AppCapabilitySchema:
    if not isinstance(payload, dict):
        raise ValueError("Capability schema must be a JSON object.")
    version = _required_str(payload, "schema_version")
    if version != CAPABILITY_SCHEMA_VERSION:
        raise ValueError(f"Unsupported capability schema version: {version}")
    project_id = _required_str(payload, "project_id")
    raw_commands = payload.get("commands")
    if not isinstance(raw_commands, list) or not raw_commands:
        raise ValueError("Capability schema must contain at least one command.")
    seen: set[str] = set()
    commands: list[CapabilityCommand] = []
    for raw_command in raw_commands:
        if not isinstance(raw_command, dict):
            raise ValueError("Each command must be an object.")
        command = _command(raw_command)
        if command.id in seen:
            raise ValueError(f"Duplicate command id: {command.id}")
        seen.add(command.id)
        commands.append(command)
    raw_manifest = payload.get("platform_capability_manifest")
    platform_manifest = (
        validate_platform_capability_manifest(raw_manifest)
        if isinstance(raw_manifest, dict) and raw_manifest
        else platform_manifest_for_schema(payload)
    )
    return AppCapabilitySchema(
        schema_version=version,
        project_id=project_id,
        commands=commands,
        subcommands=_dict_list(payload, "subcommands"),
        file_inputs=_dict_list(payload, "file_inputs"),
        outputs=_dict_list(payload, "outputs"),
        environment_variables=_dict_list(payload, "environment_variables"),
        services=_dict_list(payload, "services"),
        permissions=_str_list(payload, "permissions"),
        progress_patterns=_str_list(payload, "progress_patterns"),
        error_patterns=_str_list(payload, "error_patterns"),
        risks=_str_list(payload, "risks"),
        platform_capability_manifest=platform_manifest,
    )


def _command(payload: dict[str, Any]) -> CapabilityCommand:
    command_id = _safe_identifier(_required_str(payload, "id"), "command id")
    name = _required_str(payload, "name")
    base_command = _str_list(payload, "base_command")
    arguments = [_argument(item) for item in _dict_list(payload, "arguments")]
    safe_to_probe = bool(payload.get("safe_to_probe", False))
    destructive = bool(payload.get("destructive", False))
    if destructive and safe_to_probe:
        raise ValueError("Destructive commands cannot be marked safe to probe.")
    if safe_to_probe and not base_command:
        raise ValueError("Commands marked safe to probe require a base command binding.")
    return CapabilityCommand(
        id=command_id,
        name=name,
        description=str(payload.get("description") or "")[:1000],
        base_command=base_command,
        arguments=arguments,
        long_running=bool(payload.get("long_running", False)),
        destructive=destructive,
        safe_to_probe=safe_to_probe,
    )


def _argument(payload: dict[str, Any]) -> CapabilityArgument:
    name = _safe_identifier(_required_str(payload, "name"), "argument name")
    kind = str(payload.get("kind") or "text")
    if kind not in ARGUMENT_KINDS:
        raise ValueError(f"Unsupported argument kind: {kind}")
    flags = _str_list(payload, "flags")
    for flag in flags:
        if not flag.startswith("-") or any(char.isspace() for char in flag):
            raise ValueError(f"Invalid flag for {name}: {flag}")
    choices = _str_list(payload, "choices")
    if kind == "choice" and not choices:
        raise ValueError(f"Choice argument {name} must declare choices.")
    default = payload.get("default")
    if default is not None and not isinstance(default, (str, int, float, bool)):
        raise ValueError(f"Default for {name} must be scalar.")
    return CapabilityArgument(
        name=name,
        kind=kind,
        required=bool(payload.get("required", False)),
        flags=flags,
        choices=choices,
        default=default,
        description=str(payload.get("description") or "")[:1000],
        positional=bool(payload.get("positional", False)),
    )


def _required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is required.")
    return value.strip()


def _str_list(payload: dict[str, Any], key: str) -> list[str]:
    value = payload.get(key, [])
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{key} must be a list of strings.")
    return [item for item in value]


def _dict_list(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = payload.get(key, [])
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{key} must be a list of objects.")
    return [dict(item) for item in value]


def _safe_identifier(value: str, label: str) -> str:
    if "/" in value or "\\" in value or ".." in value or len(value) > 160:
        raise ValueError(f"Invalid {label}.")
    return value
